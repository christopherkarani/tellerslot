//! Reads a rule file to explain it: for `tellerslot-gate check`, and for the tools that `tellerslot-mcp` offers.
//! Nothing here decides anything. The core reads the same file for itself, and only its reading counts.

use std::io;
use std::os::fd::AsRawFd;
use std::os::unix::fs::MetadataExt;
use std::os::unix::net::UnixStream;
use std::path::Path;

/// A part of an `allow` line's template.
#[derive(Debug, Clone, PartialEq)]
pub enum Piece {
    Text(String),
    Id,
    UpTo(u64),
}

#[derive(Debug, Clone, PartialEq)]
pub struct Allow {
    /// The comment lines straight above.
    pub about: String,
    pub template: String,
    pub pieces: Vec<Piece>,
}

impl Allow {
    /// The request with these in its holes.
    pub fn filled(&self, mut hole: impl FnMut(&Piece) -> String) -> String {
        self.pieces.iter().map(|it| if let Piece::Text(text) = it { text.clone() } else { hole(it) }).collect()
    }

    pub fn fits(&self, request: &str) -> bool {
        let mut rest = request;
        for piece in &self.pieces {
            let size = match piece {
                Piece::Text(text) if rest.starts_with(text) => text.len(),
                Piece::Text(_) => return false,
                Piece::Id => rest.bytes().take_while(|c| c.is_ascii_alphanumeric() || b"_-".contains(c)).count(),
                Piece::UpTo(_) => rest.bytes().take_while(u8::is_ascii_digit).count(),
            };
            let (part, left) = rest.split_at(size);
            let is_number = |top: &u64| !part.starts_with('0') && part.parse().is_ok_and(|it: u64| it <= *top);
            if size == 0 || matches!(piece, Piece::UpTo(top) if !is_number(top)) {
                return false;
            }
            rest = left;
        }
        rest.is_empty()
    }
}

#[derive(Debug, Default)]
pub struct Rule {
    pub allows: Vec<Allow>,
    pub shows: Vec<String>,
    /// Why the file can't be used, each with its line's number.
    pub problems: Vec<String>,
}

/// Like eprintln!, which would end the program when the journal is gone.
#[macro_export]
macro_rules! note {
    ($($it:tt)*) => {{
        use std::io::Write as _;
        let _ = writeln!(std::io::stderr(), $($it)*);
    }};
}

/// Reads a settings file, if only root and this program's own user can have changed it.
pub fn read_settings(path: &Path) -> io::Result<Vec<u8>> {
    let named = |e: io::Error| io::Error::new(e.kind(), format!("{}: {e}", path.display()));
    let path = path.canonicalize().map_err(named)?;
    let own = unsafe { libc::geteuid() };
    for it in path.ancestors() {
        let about = it.metadata()?;
        // In a folder like /tmp, others can add files but not replace this one.
        let shared = it != path && about.mode() & libc::S_ISVTX != 0;
        if ![0, own].contains(&about.uid()) || (about.mode() & 0o022 != 0 && !shared) {
            return Err(io::Error::other(format!("others can change {}. Fix it with: chown root {0} && chmod go-w {0}", it.display())));
        }
    }
    std::fs::read(&path).map_err(named)
}

/// By name or number.
pub fn user_id(name: &str) -> Option<u32> {
    if let Ok(id) = name.parse() {
        return Some(id);
    }
    let all = std::fs::read_to_string("/etc/passwd").ok()?;
    let line = all.lines().find(|line| line.split(':').next() == Some(name))?;
    line.split(':').nth(2)?.parse().ok()
}

/// Who is at the other end.
pub fn user_of(stream: &UnixStream) -> io::Result<u32> {
    let mut who: libc::ucred = unsafe { std::mem::zeroed() };
    let mut size = size_of::<libc::ucred>() as libc::socklen_t;
    let to = (&raw mut who).cast();
    match unsafe { libc::getsockopt(stream.as_raw_fd(), libc::SOL_SOCKET, libc::SO_PEERCRED, to, &mut size) } {
        0 => Ok(who.uid),
        _ => Err(io::Error::last_os_error()),
    }
}

pub const METHODS: [&str; 5] = ["GET", "POST", "PUT", "PATCH", "DELETE"];
/// The core reads 65,536 bytes, and the stamp needs some of them.
pub const MOST_BYTES: usize = 60_000;
/// Each is a tool for the agent.
pub const MOST_ALLOWS: usize = 200;
/// The core looks for each of these words at each place of the reply.
pub const MOST_SHOWN: usize = 4096;

fn hole(inside: &str) -> Result<Piece, String> {
    if inside == "id" {
        return Ok(Piece::Id);
    }
    let digits = inside.strip_prefix("1..").unwrap_or("");
    let top = digits.parse().unwrap_or(0);
    let is_plain = digits.bytes().all(|c| c.is_ascii_digit()) && !digits.starts_with('0');
    if !is_plain || top == 0 || top > 1_000_000_000_000_000 {
        return Err(format!("{{{inside}}} is not a hole. Write {{id}}, {{1..N}} with N from 1 to 1000000000000000, or {{{{ for a plain brace"));
    }
    Ok(Piece::UpTo(top))
}

pub fn pieces(template: &str) -> Result<Vec<Piece>, String> {
    let mut all: Vec<Piece> = Vec::new();
    let mut text = String::new();
    let mut rest = template;
    while let Some(c) = rest.chars().next() {
        if c != '{' || rest.starts_with("{{") {
            text.push(c);
            rest = &rest[if c == '{' { 2 } else { c.len_utf8() }..];
            continue;
        }
        let end = rest.find('}').ok_or("a { is never closed")?;
        let piece = hole(&rest[1..end])?;
        if text.is_empty() && !all.is_empty() {
            return Err("two holes need some text between them".into());
        }
        if !text.is_empty() {
            all.push(Piece::Text(std::mem::take(&mut text)));
        }
        all.push(piece);
        rest = &rest[end + 1..];
        let next = rest.bytes().next().unwrap_or(b' ');
        let takes_it = next.is_ascii_digit() || all.last() == Some(&Piece::Id) && (next.is_ascii_alphanumeric() || b"_-".contains(&next));
        if takes_it {
            return Err(format!("the hole before \"{}\" would take that letter too, so nothing could ever fit", next as char));
        }
    }
    if !text.is_empty() {
        all.push(Piece::Text(text));
    }
    Ok(all)
}

fn allow(template: &str) -> Result<Vec<Piece>, String> {
    let mut words = template.splitn(3, ' ');
    let (method, path) = (words.next().unwrap_or(""), words.next().unwrap_or(""));
    if !METHODS.contains(&method) {
        return Err(format!("\"{method}\" is not one of GET, POST, PUT, PATCH and DELETE"));
    }
    if !path.starts_with('/') || path.starts_with("//") {
        return Err("the path has to start with one /".into());
    }
    if path.contains('#') {
        return Err("a path can't have a #, as what follows it is never sent".into());
    }
    if template.len() > 4095 {
        return Err("this is longer than any request may be, which is 4096 bytes".into());
    }
    if let Some(body) = words.next() {
        if body.is_empty() || body.starts_with(' ') {
            return Err("there is a space too many before the body".into());
        }
        if method == "GET" {
            return Err("a GET has no body".into());
        }
    }
    let pieces = pieces(template)?;
    let count = |c| pieces.iter().map(|it| if let Piece::Text(text) = it { text.matches(c).count() } else { 0 }).sum::<usize>();
    if count('{') != count('}') {
        return Err("the plain braces don't pair up. Write a plain { as {{, and a plain } as it is".into());
    }
    Ok(pieces)
}

fn show(text: &str) -> Result<(), String> {
    let words = &text[..text.find('{').unwrap_or(text.len())];
    if words.len() < 3 {
        return Err("a show line needs at least 3 letters, or it would match all over the reply".into());
    }
    if words.len() < text.len() && &text[words.len()..] != "{number}" {
        return Err("the only thing in braces that a show line may have is {number}, at its end".into());
    }
    Ok(())
}

pub fn read(text: &[u8]) -> Rule {
    let mut rule = Rule::default();
    let mut problem = |line: usize, what: String| rule.problems.push(format!("line {line}: {what}"));
    if text.len() > MOST_BYTES {
        problem(1, format!("the file has more than {MOST_BYTES} bytes"));
        return rule;
    }
    if !text.is_empty() && !text.ends_with(b"\n") {
        problem(text.split(|&c| c == b'\n').count(), "the last line has no newline, so it would be ignored".into());
    }
    let mut about: Vec<String> = Vec::new();
    for (i, line) in text.split(|&c| c == b'\n').enumerate() {
        let is_comment = line.starts_with(b"#");
        if !is_comment && !line.iter().all(|c| (32..127).contains(c)) {
            problem(i + 1, "only plain ASCII letters work here. A file from Windows has a carriage return at each line's end".into());
            continue;
        }
        let line = String::from_utf8_lossy(line);
        if is_comment {
            let text = line[1..].trim();
            // A line that was switched off takes its comment with it.
            if text.starts_with("allow ") || text.starts_with("show ") {
                about.clear();
            } else {
                about.push(text.to_string());
            }
            continue;
        }
        if let Some(template) = line.strip_prefix("allow ") {
            match allow(template) {
                Ok(pieces) => rule.allows.push(Allow { about: about.join(" "), template: template.into(), pieces }),
                Err(what) => problem(i + 1, what),
            }
        } else if let Some(text) = line.strip_prefix("show ") {
            match show(text) {
                Ok(()) => rule.shows.push(text.into()),
                Err(what) => problem(i + 1, what),
            }
        } else if !line.is_empty() {
            problem(i + 1, "a line has to start with \"allow \", \"show \" or #".into());
        }
        about.clear();
    }
    if rule.allows.len() > MOST_ALLOWS {
        rule.problems.push(format!("there are more than {MOST_ALLOWS} allow lines"));
    }
    if rule.shows.iter().map(String::len).sum::<usize>() > MOST_SHOWN {
        rule.problems.push(format!("the show lines have more than {MOST_SHOWN} letters together, and would take too long to look for"));
    }
    rule
}

/// Words for how much of something there is.
const AMOUNTS: [&str; 6] = ["amount", "quantity", "price", "total", "count", "limit"];

impl Rule {
    /// What is no mistake, but may allow more than was meant. The gate uses such a rule all the same.
    pub fn notes(&self) -> Vec<String> {
        let mut notes = Vec::new();
        for it in &self.allows {
            let line = &it.template;
            for (i, piece) in it.pieces.iter().enumerate() {
                let before = match i.checked_sub(1).map(|i| &it.pieces[i]) {
                    Some(Piece::Text(text)) => text.trim_end_matches([' ', '"', ':', '=']),
                    _ => "",
                };
                let before = before.rsplit(['"', '&', '?', ' ']).next().unwrap_or("");
                let is_bare = matches!(i.checked_sub(1).map(|i| &it.pieces[i]), Some(Piece::Text(text)) if text.trim_end().ends_with("\":"));
                let is_amount = AMOUNTS.iter().any(|word| before.to_ascii_lowercase().ends_with(word));
                if *piece == Piece::Id && (is_bare || is_amount) {
                    notes.push(format!("{line}\n        the {{id}} after {before} also fits any number, such as 9999999 or -500. Use {{1..N}} for a number, or quotes for an id"));
                }
                if let [Piece::UpTo(top), Piece::Text(dot), Piece::UpTo(more), ..] = &it.pieces[i..] {
                    if dot == "." {
                        notes.push(format!("{line}\n        {{1..{top}}}.{{1..{more}}} goes up to {top}.{more}, and not to {top}"));
                    }
                }
            }
            let own = fields(line);
            if let Some(other) = self.allows.iter().find(|it| it.template != *line && head(&it.template) == head(line) && own.is_subset(&fields(&it.template)) && own != fields(&it.template)) {
                notes.push(format!("{line}\n        leaves out what this line sets a limit for, and one line that fits is enough:\n        {}", other.template));
            }
        }
        notes
    }
}

/// The method and the path.
fn head(template: &str) -> &str {
    let end = template.match_indices([' ', '?']).nth(1).map_or(template.len(), |it| it.0);
    &template[..end]
}

/// The names of what is sent, in a form, a query or JSON.
fn fields(template: &str) -> std::collections::BTreeSet<&str> {
    let rest = &template[head(template).len()..];
    let names = rest.split(['&', ',', '?', ' ']).filter_map(|it| it.split_once(['=', ':']));
    names.map(|it| it.0.trim_matches(['"', '{', ' '])).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_example() {
        let rule = read(b"# Refund a payment\nallow POST /v1/refunds payment_intent={id}&amount={1..5000}\nshow \"amount\": {number}\n");
        assert!(rule.problems.is_empty(), "{:?}", rule.problems);
        assert_eq!(rule.allows[0].about, "Refund a payment");
        assert_eq!(rule.allows[0].pieces[1..], [Piece::Id, Piece::Text("&amount=".into()), Piece::UpTo(5000)]);
    }

    #[test]
    fn warns() {
        for (rule, count) in [
            ("allow POST /a p={id}&amount={1..5}\n", 0), ("allow POST /a p={id}&amount={id}\n", 1), ("allow POST /a p={id}\nallow POST /a p={id}&amount={1..5}\n", 1),
            ("allow POST /a {{\"p\":\"{id}\",\"n\":{1..5}}\n", 0), ("allow POST /a {{\"p\": {id}}\n", 1), ("allow POST /a n={1..50}.{1..99}\n", 1),
            ("allow GET /a\nallow GET /a?limit={1..9}\n", 1), ("allow GET /a/{id}\nallow POST /a/{id} x={1..5}\n", 0), ("allow POST /a {{\"n\":{1..5}}\nallow POST /a {{\"n\":{1..5},\"m\":{1..3}}\n", 1),
        ] {
            let rule = read(rule.as_bytes());
            assert!(rule.problems.is_empty());
            assert_eq!(rule.notes().len(), count, "{:?}", rule.notes());
        }
    }

    #[test]
    fn points_out_mistakes() {
        for bad in [
            "allow GET /a", "allow get /a\n", "allow GET a\n", "allow GET //a\n", "allow GET /{ID}\n", "allow GET /{1..0}\n",
            "allow GET /{1..05}\n", "allow GET /{1..1000000000000001}\n", "allow GET /{id\n", "allow GET /{id}-x\n",
            "allow GET /{id}{id}\n", "allow GET /{1..5}0\n", "allow GET /a b\n", "allow GET /a\r\n", "alow GET /a\n", " allow GET /a\n",
            "show a\n", "show {number}\n", "show \"n\": {id}\n", "show \"n\": {number} x\n", "allow GET /a#{id}\n", "allow GET /a/{{id}}\n", "allow POST /a {{\"n\":{1..9}}}\n",
        ] {
            assert_eq!(read(bad.as_bytes()).problems.len(), 1, "{bad:?}");
        }
        assert!(read(b"\n# \xc3\xa9\nallow POST /a {{\"n\":{1..9}}\n").problems.is_empty());
    }
}
