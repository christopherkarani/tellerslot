//! The gate: takes requests from agents, and runs the core once for each.
//!
//! It knows an agent by its Linux user. It gives the core that agent's rule, connects it to the pipe, and passes the
//! answer on only when the core ended well. It counts requests against each agent's daily limits. It never has the key.
//!
//! usage: tellerslot-gate FOLDER GATE_SOCKET PIPE_SOCKET LOG_FOLDER CORE
//!        tellerslot-gate check FILE_OR_FOLDER
//! FOLDER holds `agents` and the rules. This program is not proved. Read it.

use std::fs::{File, OpenOptions};
use std::io::{self, BufRead, BufReader, Read, Seek, Write};
use std::os::fd::{AsRawFd, FromRawFd, IntoRawFd, OwnedFd, RawFd};
use std::os::unix::fs::{FileExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tellerslot_rules::{Piece, note, read_settings, user_id, user_of};

/// How long a core may take, which is longer than the pipe's own limit.
const TIME: Duration = Duration::from_secs(25);
const MOST_ANSWER: u64 = 4 << 20;
/// For each agent. More than this many waiting requests are turned away.
const MOST_WAITING: usize = 16;
/// For each agent and day, so that none can fill the disk. A line in `agents` may give another number.
const MOST_REFUSED: u64 = 1000;
/// There has to be room for the record before anything is sent.
const FREE_BYTES: u64 = 1 << 20;

/// The pipe serves this many at once, and an agent has one request at a time.
const MOST_AGENTS: usize = 32;

const NOT_FINISHED: &[u8] = b"could not finish\n";
const NOT_SENT: &[u8] = b"not sent\n";
const OVER_LIMIT: &[u8] = b"over the daily limit\n";
const BUSY: &[u8] = b"too many requests at once\n";

struct Agent {
    name: String,
    user: u32,
    rule: PathBuf,
    /// How many requests a day may change something, and how many may only read.
    changes: u64,
    reads: u64,
    refusals: u64,
    waiting: AtomicUsize,
    /// Held while one of its requests runs, so that the counts are exact.
    today: Mutex<Counts>,
}

#[derive(Default)]
struct Counts {
    day: String,
    changes: u64,
    reads: u64,
    refused: u64,
    /// Which limits the log already says that the agent went over.
    noted: Vec<String>,
}

struct Gate {
    agents: Vec<Agent>,
    pipe: PathBuf,
    log: PathBuf,
    core: PathBuf,
}

fn stop(why: impl std::fmt::Display) -> ! {
    note!("tellerslot-gate: {why}");
    std::process::exit(2)
}

// ---- Settings

/// The groups of a user, by number and name.
fn groups_of(user: u32) -> Vec<(u32, String)> {
    let mut ids = vec![0; 1024];
    let mut count = ids.len() as i32;
    let found = unsafe {
        let Some(it) = libc::getpwuid(user).as_ref() else { return Vec::new() };
        libc::getgrouplist(it.pw_name, it.pw_gid, ids.as_mut_ptr(), &mut count)
    };
    ids.truncate(if found < 0 { ids.len() } else { count as usize });
    let all = std::fs::read_to_string("/etc/group").unwrap_or_default();
    let name_of = |id: u32| {
        let line = all.lines().find(|line| line.split(':').nth(2) == Some(&id.to_string()));
        line.and_then(|line| line.split(':').next()).unwrap_or("").to_string()
    };
    ids.into_iter().map(|id| (id, name_of(id))).collect()
}

/// Whoever is in one of these can become root.
const LIKE_ROOT: [&str; 6] = ["root", "sudo", "wheel", "docker", "lxd", "disk"];

/// Each line is like: agent support-bot user support rule support-bot.rule changes 20 reads 1000
fn read_agents(folder: &Path) -> Vec<Agent> {
    let path = folder.join("agents");
    let text = read_settings(&path).unwrap_or_else(|e| stop(format!("{}: {e}", path.display())));
    let text = String::from_utf8(text).unwrap_or_else(|e| stop(format!("agents: {e}")));
    let mut agents: Vec<Agent> = Vec::new();
    // Groups that lead to the pipe, the settings or the log.
    let mut closed = vec![unsafe { libc::getegid() }; 1];
    let mut own = [0; 256];
    let count = unsafe { libc::getgroups(own.len() as i32, own.as_mut_ptr()) };
    closed.extend(&own[..count.max(0) as usize]);
    closed.extend(std::fs::metadata(folder.join("key")).map(|it| it.gid()));
    for line in text.lines().filter(|line| !line.is_empty() && !line.starts_with('#')) {
        let mut words: Vec<&str> = line.split(' ').collect();
        let most_refused = MOST_REFUSED.to_string();
        if words.len() == 10 {
            words.extend(["refusals", &most_refused]);
        }
        let ["agent", name, "user", user, "rule", rule, "changes", changes, "reads", reads, "refusals", refusals] = words[..] else {
            stop(format!("agents: a line has to be like \"agent NAME user USER rule FILE changes N reads N\": {line}"));
        };
        if !(1..=32).contains(&name.len()) || !name.bytes().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-') {
            stop(format!("agents: {name}: a name is 1 to 32 of a-z, 0-9 and -"));
        }
        let user = user_id(user).unwrap_or_else(|| stop(format!("agents: there is no user {user}")));
        if user == 0 {
            stop("agents: root can read every key, so it can't be an agent");
        }
        let has_key = std::fs::metadata(folder.join("key")).is_ok_and(|it| it.uid() == user);
        if has_key || user == unsafe { libc::geteuid() } {
            stop("agents: an agent can't be the user of the gate or of the pipe");
        }
        for (id, group) in groups_of(user) {
            if closed.contains(&id) {
                stop(format!("agents: {name}: its user is in the group {group}, which would let it go around the gate"));
            }
            if LIKE_ROOT.contains(&group.as_str()) {
                note!("tellerslot-gate: WARNING: {name}: its user is in the group {group}, so it can become root and read the key");
            }
        }
        if agents.iter().any(|it| it.user == user || it.name == name) {
            stop(format!("agents: {name}: each agent needs a name and a user of its own"));
        }
        if rule.contains('/') {
            stop(format!("agents: {rule}: rules are files in the same folder"));
        }
        let number = |it: &str| it.parse().unwrap_or_else(|_| stop(format!("agents: {it} is not a number")));
        let agent = Agent {
            name: name.into(),
            user,
            rule: folder.join(rule),
            changes: number(changes),
            reads: number(reads),
            refusals: number(refusals),
            waiting: AtomicUsize::new(0),
            today: Mutex::default(),
        };
        agents.push(agent);
    }
    if agents.len() > MOST_AGENTS {
        stop(format!("agents: there are more than {MOST_AGENTS}"));
    }
    agents
}

fn read_rule(agent: &Agent) -> io::Result<Vec<u8>> {
    let text = read_settings(&agent.rule)?;
    match tellerslot_rules::read(&text).problems.first() {
        None => Ok(text),
        Some(problem) => Err(io::Error::other(format!("{}: {problem}", agent.rule.display()))),
    }
}

// ---- The log

/// `2026-12-30T17:42:07Z`
fn time_text(now: SystemTime) -> String {
    let seconds = now.duration_since(UNIX_EPOCH).unwrap_or_default().as_secs();
    // Howard Hinnant's days_from_civil, the other way round.
    let days = seconds / 86400 + 719468;
    let era = days / 146097;
    let of_era = days % 146097;
    let year_of_era = (of_era - of_era / 1460 + of_era / 36524 - of_era / 146096) / 365;
    let of_year = of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let shifted = (5 * of_year + 2) / 153;
    let (day, month) = (of_year - (153 * shifted + 2) / 5 + 1, if shifted < 10 { shifted + 3 } else { shifted - 9 });
    let year = year_of_era + era * 400 + u64::from(month <= 2);
    let (h, m, s) = (seconds / 3600 % 24, seconds / 60 % 60, seconds % 60);
    format!("{year:04}-{month:02}-{day:02}T{h:02}:{m:02}:{s:02}Z")
}

fn log_path(gate: &Gate, agent: &Agent, day: &str) -> PathBuf {
    gate.log.join(format!("{day}.{}.log", agent.name))
}

/// One file for each day and agent, so that only one core at a time writes to it. Each write goes to its end in one piece, and is on the disk before it returns.
fn open_log(path: &Path) -> io::Result<File> {
    let is_new = !path.exists();
    let file = OpenOptions::new().append(true).read(true).create(true).mode(0o640).custom_flags(libc::O_DSYNC).open(path)?;
    if is_new {
        File::open(path.parent().unwrap_or(path))?.sync_all()?;
    }
    let mut room: libc::statvfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstatvfs(file.as_raw_fd(), &mut room) } != 0 || room.f_bavail * room.f_frsize < FREE_BYTES {
        return Err(io::Error::other("there is no room left for the log"));
    }
    Ok(file)
}

fn only_reads(request: &[u8]) -> bool {
    request.starts_with(b"GET ")
}

/// How much of today's limits the agent has used, by the log, which still knows it after a restart.
fn count_today(gate: &Gate, agent: &Agent, day: &str) -> io::Result<Counts> {
    let mut counts = Counts { day: day.into(), ..Counts::default() };
    let file = match File::open(log_path(gate, agent, day)) {
        Ok(file) => file,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(counts),
        Err(e) => return Err(e),
    };
    for line in BufReader::new(file).split(b'\n') {
        let line = line?;
        // The id, the agent, the time, and what happened.
        let mut words = line.splitn(5, |&c| c == b' ').skip(3);
        match words.next() {
            Some(b"allowed") if only_reads(words.next().unwrap_or(b"")) => counts.reads += 1,
            Some(b"allowed") => counts.changes += 1,
            Some(b"refused" | b"unreadable") => counts.refused += 1,
            Some(b"over-limit") => counts.noted.push(String::from_utf8_lossy(words.next().unwrap_or(b"")).into_owned()),
            _ => {}
        }
    }
    Ok(counts)
}

// ---- One request

/// A file with no name, that holds these bytes and is read from its start.
fn unnamed(parts: &[&[u8]]) -> io::Result<OwnedFd> {
    let fd = unsafe { libc::memfd_create(c"tellerslot".as_ptr(), libc::MFD_CLOEXEC) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    let mut file = unsafe { File::from_raw_fd(fd) };
    for part in parts {
        file.write_all(part)?;
    }
    file.rewind()?;
    Ok(file.into())
}

/// Runs the core, and gives its answer if it ended well.
fn run_core(gate: &Gate, given: OwnedFd, ask: OwnedFd, log: &File) -> io::Result<Vec<u8>> {
    // With no pipe, the core still records and answers a refusal. For an allowed request, its write then fails.
    let pipe = UnixStream::connect(&gate.pipe).or_else(|e| {
        note!("tellerslot-gate: can't reach the pipe: {e}");
        UnixStream::pair().map(|both| both.0)
    })?;
    let channels: [RawFd; 4] = [given.as_raw_fd(), pipe.as_raw_fd(), pipe.as_raw_fd(), log.as_raw_fd()];
    let mut command = Command::new(&gate.core);
    command.env_clear().current_dir("/").stdin(ask).stdout(Stdio::piped()).stderr(Stdio::null());
    unsafe {
        command.pre_exec(move || {
            // First out of the way, then to 3, 4, 5 and 6.
            let mut copies = [0; 4];
            for (copy, fd) in copies.iter_mut().zip(channels) {
                *copy = libc::fcntl(fd, libc::F_DUPFD, 10);
                if *copy < 0 {
                    return Err(io::Error::last_os_error());
                }
            }
            for (copy, to) in copies.into_iter().zip(3..) {
                if libc::dup2(copy, to) < 0 {
                    return Err(io::Error::last_os_error());
                }
            }
            // std's own channel for errors closes itself when the core starts, so mark the rest and don't close them.
            if libc::syscall(libc::SYS_close_range, 7, u32::MAX, libc::CLOSE_RANGE_CLOEXEC) != 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(())
        });
    }
    let mut core = command.spawn()?;
    drop((command, pipe));
    let mut out = core.stdout.take().ok_or(io::ErrorKind::BrokenPipe)?;
    let until = Instant::now() + TIME;
    let mut answer = Vec::new();
    let read = loop {
        let left = until.saturating_duration_since(Instant::now());
        let mut wait = libc::pollfd { fd: out.as_raw_fd(), events: libc::POLLIN, revents: 0 };
        if left.is_zero() || unsafe { libc::poll(&mut wait, 1, left.as_millis() as i32 + 1) } < 0 {
            break Err(io::Error::from(io::ErrorKind::TimedOut));
        }
        if wait.revents == 0 {
            continue;
        }
        let mut part = [0; 65536];
        match out.read(&mut part) {
            Ok(0) => break Ok(()),
            Ok(count) => answer.extend_from_slice(&part[..count]),
            Err(e) => break Err(e),
        }
        if answer.len() as u64 > MOST_ANSWER {
            break Err(io::ErrorKind::FileTooLarge.into());
        }
    };
    // It closes its output only by ending, so a core that did is gone at once.
    while read.is_ok() && core.try_wait()?.is_none() && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(1));
    }
    let _ = core.kill();
    let status = core.wait()?;
    read?;
    if !status.success() {
        return Err(io::Error::other(format!("the core ended with {status}")));
    }
    Ok(answer)
}

fn new_id() -> io::Result<String> {
    let mut bytes = [0; 8];
    File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

/// Gives the answer, or an error from before the core was started, when nothing can have been sent.
fn handle(gate: &Gate, agent: &Agent, request: &[u8], from: &UnixStream) -> io::Result<Vec<u8>> {
    let mut today = agent.today.lock().map_err(|_| io::ErrorKind::Other)?;
    // This may have waited for others. If nobody waits for the answer any more, they may well ask again.
    let mut client = libc::pollfd { fd: from.as_raw_fd(), events: 0, revents: 0 };
    if unsafe { libc::poll(&mut client, 1, 0) } < 0 || client.revents != 0 {
        return Err(io::Error::other("the agent has gone"));
    }
    let time = time_text(SystemTime::now());
    let day = &time[..10];
    if today.day != day {
        *today = count_today(gate, agent, day)?;
    }
    let rule = read_rule(agent)?;
    let mut log = open_log(&log_path(gate, agent, day))?;
    // If the disk was full, or the power went, the last line may have no end.
    end_line(&mut log)?;
    let id = new_id()?;
    let (used, most, kind) = if only_reads(request) { (today.reads, agent.reads, "reads") } else { (today.changes, agent.changes, "changes") };
    let over = if today.refused >= agent.refusals { Some("refusals") } else if used >= most { Some(kind) } else { None };
    if let Some(kind) = over {
        if !today.noted.iter().any(|it| it == kind) {
            log.write_all(format!("{id} {} {time} over-limit {kind}\n", agent.name).as_bytes())?;
            today.noted.push(kind.into());
        }
        return Ok(OVER_LIMIT.into());
    }
    let stamp = format!("{id} {} {time}\n", agent.name);
    let given = unnamed(&[stamp.as_bytes(), &rule])?;
    let request_file = unnamed(&[request])?;
    let done = run_core(gate, given, request_file, &log);
    let was_refused = matches!(&done, Ok(it) if it == b"refused\n" || it == b"unreadable\n");
    if was_refused {
        today.refused += 1;
    } else {
        // A core that didn't finish may have sent the request, so that counts too.
        *(if only_reads(request) { &mut today.reads } else { &mut today.changes }) += 1;
        let outcome = match &done {
            Ok(answer) => String::from_utf8_lossy(answer.split(|&c| c == b'\n').next().unwrap_or(b"")).into_owned(),
            Err(_) => "could not finish".into(),
        };
        let line = format!("{id} {} {} done {outcome}\n", agent.name, time_text(SystemTime::now()));
        if let Err(e) = end_line(&mut log).and_then(|()| log.write_all(line.as_bytes())) {
            note!("tellerslot-gate: {}: can't write to the log: {e}", agent.name);
        }
    }
    Ok(done.unwrap_or_else(|e| {
        note!("tellerslot-gate: {}: {id}: {e}", agent.name);
        NOT_FINISHED.into()
    }))
}

/// A core that was stopped in the middle of its line leaves it with no end.
fn end_line(log: &mut File) -> io::Result<()> {
    let size = log.metadata()?.len();
    let mut last = [b'\n'];
    if size > 0 {
        log.read_exact_at(&mut last, size - 1)?;
    }
    if last != [b'\n'] { log.write_all(b"\n") } else { Ok(()) }
}

/// Closing a socket that still holds something unread would take the answer away from the other side.
fn leave(mut stream: &UnixStream, answer: &[u8]) -> io::Result<()> {
    stream.write_all(answer)?;
    stream.set_nonblocking(true)?;
    io::copy(&mut stream.take(1 << 20), &mut io::sink()).map(|_| ())
}

/// One line in, one answer out. `rule` by itself gives the agent its own rule, which it needs to know what to ask.
fn serve(gate: &Gate, agent: &Agent, stream: UnixStream) -> io::Result<()> {
    stream.set_read_timeout(Some(Duration::from_secs(5)))?;
    stream.set_write_timeout(Some(Duration::from_secs(5)))?;
    let mut request = Vec::new();
    BufReader::new((&stream).take(4097)).read_until(b'\n', &mut request)?;
    let answer = if request == b"rule\n" { read_rule(agent) } else { handle(gate, agent, &request, &stream) };
    let answer = answer.unwrap_or_else(|e| {
        note!("tellerslot-gate: {}: nothing was sent: {e}", agent.name);
        NOT_SENT.into()
    });
    leave(&stream, &answer)
}

fn check(path: &str) -> ! {
    if Path::new(path).is_dir() {
        // What root can read isn't what the gate can.
        let gate = unsafe { libc::getpwnam(c"tellerslot-gate".as_ptr()).as_ref() };
        if let Some(gate) = gate.filter(|_| unsafe { libc::geteuid() } == 0) {
            let failed = unsafe {
                libc::initgroups(gate.pw_name, gate.pw_gid) != 0 || libc::setgid(gate.pw_gid) != 0 || libc::setuid(gate.pw_uid) != 0
            };
            if failed {
                stop("can't become the user tellerslot-gate");
            }
        }
        let mut is_good = true;
        let agents = read_agents(Path::new(path));
        if agents.is_empty() {
            println!("There are no agents yet. Is the # still there, before the example in {path}/agents?");
        }
        for it in agents {
            if let Err(e) = read_rule(&it) {
                println!("PROBLEM {e}");
                is_good = false;
            }
            println!("{} is user {}, and may use {} for {} changes and {} reads a day", it.name, it.user, it.rule.display(), it.changes, it.reads);
        }
        println!("This is what the files say. A change to the agents holds once the gate is restarted. The file service isn't checked here: see whether the pipe starts");
        std::process::exit(if is_good { 0 } else { 1 })
    }
    let rule = tellerslot_rules::read(&read_settings(Path::new(path)).unwrap_or_else(|e| stop(format!("{path}: {e}"))));
    for it in &rule.allows {
        let example = it.filled(|hole| if let Piece::UpTo(top) = hole { top.to_string() } else { "abc_123".into() });
        let about = if it.about.is_empty() { "nothing, as there is no comment above it" } else { &it.about };
        println!("allows  {}\n        for example: {example}\n        the agent is told: {about}", it.template);
        if it.template.starts_with("GET ") {
            println!("        it counts as a request that only reads, and the agent is told so too");
        }
    }
    for it in &rule.shows {
        println!("shows   {it}");
    }
    for it in rule.notes() {
        println!("NOTE    {it}");
    }
    for it in &rule.problems {
        println!("PROBLEM {it}");
    }
    std::process::exit(if rule.problems.is_empty() { 0 } else { 1 })
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let [folder, path, pipe, log, core] = match &args[1..] {
        [what, path] if what == "check" => check(path),
        [folder, path, pipe, log, core] => [folder, path, pipe, log, core].map(PathBuf::from),
        _ => stop("usage: tellerslot-gate FOLDER GATE_SOCKET PIPE_SOCKET LOG_FOLDER CORE, or tellerslot-gate check FILE_OR_FOLDER"),
    };
    // Nothing of this program's own may have a number that the core's channels need.
    while File::open("/dev/null").unwrap_or_else(|e| stop(e)).into_raw_fd() < 9 {}
    let agents = read_agents(&folder);
    // The rule is read again for each request. A mistake in one agent's doesn't stop the others.
    for e in agents.iter().filter_map(|it| read_rule(it).err()) {
        note!("tellerslot-gate: {e}");
    }
    let gate = Arc::new(Gate { agents, pipe, log, core });
    for agent in &gate.agents {
        let path = log_path(&gate, agent, &time_text(SystemTime::now())[..10]);
        open_log(&path).unwrap_or_else(|e| stop(format!("{}: {e}", path.display())));
    }
    let _ = std::fs::remove_file(&path);
    let listener = UnixListener::bind(&path).unwrap_or_else(|e| stop(format!("{}: {e}", path.display())));
    // Anyone may connect. Who they are decides the rest.
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o666)).unwrap_or_else(|e| stop(e));
    for stream in listener.incoming().flatten() {
        let user = user_of(&stream);
        let Some(i) = gate.agents.iter().position(|it| user.as_ref().is_ok_and(|user| *user == it.user)) else {
            let _ = leave(&stream, b"you are not an agent here\n");
            continue;
        };
        if gate.agents[i].waiting.fetch_add(1, Ordering::SeqCst) >= MOST_WAITING {
            gate.agents[i].waiting.fetch_sub(1, Ordering::SeqCst);
            let _ = leave(&stream, BUSY);
            continue;
        }
        let own = gate.clone();
        let started = std::thread::Builder::new().spawn(move || {
            let _ = serve(&own, &own.agents[i], stream);
            own.agents[i].waiting.fetch_sub(1, Ordering::SeqCst);
        });
        if started.is_err() {
            gate.agents[i].waiting.fetch_sub(1, Ordering::SeqCst);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn writes_times() {
        for (seconds, text) in [
            (0, "1970-01-01T00:00:00Z"), (951782399, "2000-02-28T23:59:59Z"), (951782400, "2000-02-29T00:00:00Z"),
            (1798648920, "2026-12-30T16:42:00Z"), (4107542400, "2100-03-01T00:00:00Z"),
        ] {
            assert_eq!(time_text(UNIX_EPOCH + Duration::from_secs(seconds)), text);
        }
    }
}
