//! The pipe: the only part of Tellerslot that has the service's key.
//!
//! For each connection it reads one message that the core let through, adds the key, sends it to the one service that
//! it is set up for, and copies the reply back. It doesn't check the rule, and it takes no decision by the key.
//!
//! usage: tellerslot-pipe FOLDER SOCKET
//! FOLDER holds `service` (where to send) and `key`. This program is not proved. Read it.

use rustls::pki_types::{CertificateDer, ServerName, pem::PemObject};
use rustls::{ClientConfig, ClientConnection, RootCertStore, StreamOwned};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};
use tellerslot_rules::{note, read_settings, user_id, user_of};

/// The whole exchange has to fit in this, and the launcher waits a little longer.
const TIME: Duration = Duration::from_secs(20);
const MOST_REPLY: usize = 1 << 20;
const MOST_AT_ONCE: usize = 32;

struct Service {
    host: String,
    address: String,
    /// Lines to add to each request, with the key in its place.
    headers: String,
    tls: Arc<ClientConfig>,
}

fn stop(why: impl std::fmt::Display) -> ! {
    note!("tellerslot-pipe: {why}");
    std::process::exit(2)
}

/// Keeps the key out of crash dumps and swap, and away from debuggers of the same user.
fn stay_private() {
    let none = libc::rlimit { rlim_cur: 0, rlim_max: 0 };
    unsafe {
        if libc::prctl(libc::PR_SET_DUMPABLE, 0, 0, 0, 0) != 0 || libc::setrlimit(libc::RLIMIT_CORE, &none) != 0 {
            stop("can't turn off crash dumps");
        }
        // Under a limit, later allocations would fail instead.
        let mut limit = none;
        libc::getrlimit(libc::RLIMIT_MEMLOCK, &mut limit);
        if limit.rlim_cur != libc::RLIM_INFINITY || libc::mlockall(libc::MCL_CURRENT | libc::MCL_FUTURE) != 0 {
            note!("tellerslot-pipe: note: can't lock memory, so the key could reach swap. Set the memlock limit to infinity");
        }
    }
}

fn read_key(path: &Path) -> String {
    let about = std::fs::metadata(path).unwrap_or_else(|e| stop(format!("can't read the key: {e}")));
    if about.permissions().mode() & 0o077 != 0 || about.uid() != unsafe { libc::geteuid() } {
        stop("the key's file has to belong to this program's user, and be closed to all others (chmod 600)");
    }
    let key = std::fs::read_to_string(path).unwrap_or_else(|e| stop(format!("can't read the key: {}", e.kind())));
    let key = key.trim_end_matches('\n').to_string();
    if !(16..=4096).contains(&key.len()) || !key.bytes().all(|c| (33..127).contains(&c)) {
        stop("the key has to be 16 to 4096 plain characters with no space");
    }
    key
}

fn read_service(folder: &Path) -> Service {
    let key = read_key(&folder.join("key"));
    if std::fs::metadata(folder.join("service")).is_ok_and(|it| it.mode() & 0o007 != 0) {
        stop("anyone can read the file service. Fix it with: chmod o= service");
    }
    let text = read_settings(&folder.join("service")).unwrap_or_else(|e| stop(format!("can't read service: {e}")));
    let text = String::from_utf8(text).unwrap_or_else(|e| stop(format!("service: {e}")));
    let (mut host, mut address, mut ca) = (String::new(), String::new(), None);
    let (mut headers, mut has_auth) = (String::new(), false);
    for line in text.lines().filter(|line| !line.is_empty() && !line.starts_with('#')) {
        match line.split_once(' ') {
            Some(("host", it)) if host.is_empty() => host = it.into(),
            Some(("address", it)) if address.is_empty() => address = it.into(),
            Some(("ca", it)) if ca.is_none() => ca = Some(it.to_string()),
            Some(("header", it)) => {
                let is_plain = it.bytes().all(|c| (32..127).contains(&c));
                let name = it.split_once(": ").map_or("", |it| it.0);
                if !is_plain || name.is_empty() || !name.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-') {
                    stop("a header line has to be like: header Name: value");
                }
                has_auth |= it.contains("{key}");
                headers += &format!("{}\r\n", it.replace("{key}", &key));
            }
            _ => stop(format!("service: can't use the line that starts with \"{}\", or it is there twice", line.split(' ').next().unwrap_or(""))),
        }
    }
    if !has_auth {
        headers += &format!("Authorization: Bearer {key}\r\n");
    }
    if host.is_empty() || !host.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'.' || c == b'-') {
        stop("service needs a line like: host api.example.com");
    }
    if let Err(e) = ServerName::try_from(host.as_str()) {
        stop(format!("service: {host}: {e}"));
    }
    if address.is_empty() {
        address = format!("{host}:443");
    }
    if !address.rsplit_once(':').is_some_and(|it| it.1.parse::<u16>().is_ok()) {
        stop("service: the address needs a port, like: address 10.0.0.5:8443");
    }
    let mut roots = RootCertStore::empty();
    match ca {
        None => roots.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned()),
        Some(path) => {
            let all = read_settings(Path::new(&path)).unwrap_or_else(|e| stop(format!("ca: {e}")));
            for it in CertificateDer::pem_slice_iter(&all) {
                let is_added = it.map_err(|e| e.to_string()).and_then(|it| roots.add(it).map_err(|e| e.to_string()));
                is_added.unwrap_or_else(|e| stop(format!("ca: {path}: {e}")));
            }
            if roots.is_empty() {
                stop(format!("ca: {path} has no certificate"));
            }
        }
    }
    let provider = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
    let tls = ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .unwrap_or_else(|e| stop(e))
        .with_root_certificates(roots)
        .with_no_client_auth();
    Service { host, address, headers, tls: Arc::new(tls) }
}

/// A socket on which no single wait goes past the deadline.
struct Timed {
    socket: TcpStream,
    until: Instant,
}

impl Timed {
    fn left(&self) -> io::Result<Option<Duration>> {
        match self.until.checked_duration_since(Instant::now()) {
            Some(left) if !left.is_zero() => Ok(Some(left)),
            _ => Err(io::ErrorKind::TimedOut.into()),
        }
    }
}

impl Read for Timed {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        self.socket.set_read_timeout(self.left()?)?;
        self.socket.read(buffer)
    }
}

impl Write for Timed {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        self.socket.set_write_timeout(self.left()?)?;
        self.socket.write(bytes)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.socket.flush()
    }
}

/// The core's message is `METHOD PATH` or `METHOD PATH BODY`. The checks here can't fail for a rule that
/// `tellerslot-gate check` accepts. They keep a mistaken rule from sending something that isn't one request.
fn request_for(service: &Service, message: &str) -> Option<String> {
    let mut words = message.splitn(3, ' ');
    let (method, path, body) = (words.next()?, words.next()?, words.next().unwrap_or(""));
    let is_plain = message.bytes().all(|c| (32..127).contains(&c));
    if !is_plain || !["GET", "POST", "PUT", "PATCH", "DELETE"].contains(&method) || !path.starts_with('/') || path.contains('#') {
        return None;
    }
    let mut request = format!(
        "{method} {path} HTTP/1.1\r\nHost: {}\r\nUser-Agent: tellerslot\r\nAccept: application/json\r\nConnection: close\r\n{}",
        service.host, service.headers
    );
    if method != "GET" {
        let kind = if body.starts_with(['{', '[']) { "application/json" } else { "application/x-www-form-urlencoded" };
        if !body.is_empty() {
            request += &format!("Content-Type: {kind}\r\n");
        }
        request += &format!("Content-Length: {}\r\n", body.len());
    }
    Some(request + "\r\n" + body)
}

/// How the end of the reply's body is known.
enum Ends {
    After(usize),
    InChunks,
    WithTheConnection,
}

/// A number with nothing but digits in it.
fn number(text: &[u8], base: u32) -> Option<usize> {
    let text = std::str::from_utf8(text).ok()?.trim();
    if text.starts_with('+') { None } else { usize::from_str_radix(text, base).ok() }
}

/// Reads one reply, and gives its head and body as if the body had been sent in one piece.
fn read_reply(from: &mut impl Read) -> io::Result<Vec<u8>> {
    let bad = || io::Error::from(io::ErrorKind::InvalidData);
    let mut from = BufReader::new(from.take(MOST_REPLY as u64));
    loop {
        let mut head = Vec::new();
        while !head.ends_with(b"\r\n\r\n") {
            if from.read_until(b'\n', &mut head)? == 0 || !head.ends_with(b"\r\n") || !head.starts_with(b"HTTP/1.") {
                return Err(bad());
            }
        }
        let mut headers = [httparse::EMPTY_HEADER; 128];
        let mut parsed = httparse::Response::new(&mut headers);
        parsed.parse(&head).map_err(|_| bad())?;
        let code = parsed.code.ok_or_else(bad)?;
        let is_old = parsed.version == Some(0);
        let value_of = |name: &str| parsed.headers.iter().find(|h| h.name.eq_ignore_ascii_case(name)).map(|h| h.value);
        // With two of these, it isn't clear where the body ends.
        let sizes = parsed.headers.iter().filter(|h| ["transfer-encoding", "content-length"].iter().any(|it| h.name.eq_ignore_ascii_case(it)));
        if sizes.count() > 1 {
            return Err(bad());
        }
        let ends = if code == 204 || code == 304 {
            Ends::After(0)
        } else if let Some(how) = value_of("transfer-encoding") {
            if !how.eq_ignore_ascii_case(b"chunked") {
                return Err(bad());
            }
            Ends::InChunks
        } else if let Some(size) = value_of("content-length") {
            Ends::After(number(size, 10).ok_or_else(bad)?)
        } else {
            Ends::WithTheConnection
        };
        if (100..200).contains(&code) {
            continue;
        }
        // The core reads the status of HTTP/1.1 only, and to the agent both mean the same.
        if is_old {
            head[..8].copy_from_slice(b"HTTP/1.1");
        }
        match ends {
            Ends::After(size) => {
                let start = head.len();
                (&mut from).take(size as u64).read_to_end(&mut head)?;
                if head.len() - start != size {
                    return Err(bad());
                }
            }
            Ends::WithTheConnection => {
                from.read_to_end(&mut head)?;
                if from.get_ref().limit() == 0 {
                    return Err(bad());
                }
            }
            Ends::InChunks => loop {
                let mut line = String::new();
                from.read_line(&mut line)?;
                let size = line.strip_suffix("\r\n").and_then(|it| number(it.split(';').next()?.as_bytes(), 16)).ok_or_else(bad)?;
                if size == 0 {
                    // More headers may follow, and then an empty line.
                    while line != "\r\n" {
                        line.clear();
                        if from.read_line(&mut line)? == 0 {
                            return Err(bad());
                        }
                    }
                    break;
                }
                let start = head.len();
                (&mut from).take(size as u64).read_to_end(&mut head)?;
                let mut end = [0; 2];
                from.read_exact(&mut end)?;
                if head.len() - start != size || &end != b"\r\n" {
                    return Err(bad());
                }
            },
        }
        return Ok(head);
    }
}

fn exchange(service: &Service, request: &str) -> io::Result<Vec<u8>> {
    let until = Instant::now() + TIME;
    let mut last = io::Error::from(io::ErrorKind::NotFound);
    let mut socket = None;
    let addresses: Vec<_> = service.address.to_socket_addrs()?.collect();
    for (i, address) in addresses.iter().enumerate() {
        // The last ones get their turn too, and there is time left for the reply.
        let share = until.saturating_duration_since(Instant::now()) / 2 / (addresses.len() - i) as u32;
        match TcpStream::connect_timeout(address, share.max(Duration::from_millis(1))) {
            Ok(it) => {
                socket = Some(it);
                break;
            }
            Err(e) => last = e,
        }
    }
    let socket = socket.ok_or(last)?;
    socket.set_nodelay(true)?;
    let name = ServerName::try_from(service.host.clone()).map_err(io::Error::other)?;
    let tls = ClientConnection::new(service.tls.clone(), name).map_err(io::Error::other)?;
    let mut stream = StreamOwned::new(tls, Timed { socket, until });
    stream.write_all(request.as_bytes())?;
    stream.flush()?;
    read_reply(&mut stream)
}

/// Any failure looks the same to the core: a reply that is empty. It is never sent again, since it may have arrived.
fn serve(service: &Service, mut core: UnixStream) -> io::Result<()> {
    core.set_read_timeout(Some(TIME))?;
    core.set_write_timeout(Some(TIME))?;
    let mut message = String::new();
    BufReader::new((&core).take(4097)).read_line(&mut message)?;
    // The core was stopped, or had nothing to send.
    let Some(message) = message.strip_suffix('\n') else { return Ok(()) };
    let Some(request) = request_for(service, message) else {
        note!("tellerslot-pipe: the rule let through something that isn't a request. Run tellerslot-gate check on it");
        return Ok(());
    };
    match exchange(service, &request) {
        Ok(reply) => core.write_all(&reply),
        Err(e) => {
            // rustls and std never put what was sent into an error.
            note!("tellerslot-pipe: no reply from {}: {e}", service.host);
            Ok(())
        }
    }
}

fn main() {
    stay_private();
    let args: Vec<String> = std::env::args().collect();
    let [_, folder, path, gate] = &args[..] else { stop("usage: tellerslot-pipe FOLDER SOCKET GATE_USER") };
    let gate = user_id(gate).unwrap_or_else(|| stop(format!("there is no user {gate}")));
    let service: &'static Service = Box::leak(Box::new(read_service(Path::new(folder))));
    let _ = std::fs::remove_file(path);
    let listener = UnixListener::bind(path).unwrap_or_else(|e| stop(format!("{path}: {e}")));
    // Only its group may connect. The launcher is in it, and the agents aren't.
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o660)).unwrap_or_else(|e| stop(e));
    static OPEN: AtomicUsize = AtomicUsize::new(0);
    for core in listener.incoming().flatten() {
        if !user_of(&core).is_ok_and(|it| it == gate) {
            note!("tellerslot-pipe: someone other than the gate connected, and got nothing. Who is in this program's group?");
            continue;
        }
        if OPEN.fetch_add(1, Ordering::SeqCst) >= MOST_AT_ONCE {
            OPEN.fetch_sub(1, Ordering::SeqCst);
            continue;
        }
        let started = std::thread::Builder::new().spawn(move || {
            let _ = serve(service, core);
            OPEN.fetch_sub(1, Ordering::SeqCst);
        });
        if started.is_err() {
            OPEN.fetch_sub(1, Ordering::SeqCst);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn reply(text: &str) -> Option<String> {
        read_reply(&mut text.as_bytes()).ok().map(|it| String::from_utf8(it).unwrap())
    }

    #[test]
    fn reads_every_kind_of_body() {
        let by = |head: &str, body: &str| reply(&format!("HTTP/1.1 200 OK\r\n{head}\r\n{body}")).map(|it| it.split("\r\n\r\n").nth(1).unwrap().to_string());
        assert_eq!(by("Content-Length: 5\r\n", "hello, more").unwrap(), "hello");
        assert_eq!(by("", "to the end").unwrap(), "to the end");
        assert_eq!(by("Transfer-Encoding: chunked\r\n", "3;x=1\r\nabc\r\nA\r\n0123456789\r\n0\r\n\r\n").unwrap(), "abc0123456789");
        assert_eq!(by("Content-Length: 50\r\n", "cut short"), None);
        assert_eq!(by("Transfer-Encoding: chunked\r\n", "3\r\nabc\r\n"), None);
        assert_eq!(by("Transfer-Encoding: chunked\r\n", "3\r\nabcd\r\n0\r\n\r\n"), None);
        assert_eq!(by("Transfer-Encoding: gzip\r\n", "abc"), None);
        assert_eq!(by("Content-Length: x\r\n", "abc"), None);
        assert_eq!(reply("HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 204 No Content\r\n\r\n").unwrap(), "HTTP/1.1 204 No Content\r\n\r\n");
        for cut in ["10\r\n0123456789abcdef\r\n0", "0\r\n", "0\r\nX: y\r\n", "+3\r\nabc\r\n0\r\n\r\n"] {
            assert_eq!(by("Transfer-Encoding: chunked\r\n", cut), None, "{cut:?}");
        }
        assert_eq!(by("Transfer-Encoding: chunked\r\n", "3\r\nabc\r\n0\r\nX: y\r\n\r\n").unwrap(), "abc");
        assert_eq!(by("Content-Length: +3\r\n", "abc"), None);
        assert_eq!(reply("\r\nHTTP/1.0 200 OK\r\n\r\nabc"), None);
        assert_eq!(reply("HTTP/1.1 200 OK\nA: b\n\nabc\r\n\r\n"), None);
        assert_eq!(reply("nonsense"), None);
        assert_eq!(reply(""), None);
    }
}
