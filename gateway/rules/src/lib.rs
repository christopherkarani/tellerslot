//! Reads a rule file to explain it: for `tellerslot-gate check`, and for the tools that `tellerslot-mcp` offers.
//! Nothing here decides anything. The core reads the same file for itself, and only its reading counts.

use std::io;
use std::os::unix::fs::MetadataExt;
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

#[derive(Debug, Default)]
pub struct Rule {
    pub allows: Vec<Allow>,
    pub shows: Vec<String>,
    /// Why the file can't be used, each with its line's number.
    pub problems: Vec<String>,
}

/// Reads a settings file, if only root and this program's own user can have changed it.
pub fn read_settings(path: &Path) -> io::Result<Vec<u8>> {
    let path = path.canonicalize()?;
    let own = unsafe { libc::geteuid() };
    for it in path.ancestors() {
        let about = it.metadata()?;
        // In a folder like /tmp, others can add files but not replace this one.
        let shared = it != path && about.mode() & libc::S_ISVTX != 0;
        if ![0, own].contains(&about.uid()) || (about.mode() & 0o022 != 0 && !shared) {
            return Err(io::Error::other(format!("others can change {}. Fix it with: chown root {0} && chmod go-w {0}", it.display())));
        }
    }
    std::fs::read(path)
}

pub const METHODS: [&str; 5] = ["GET", "POST", "PUT", "PATCH", "DELETE"];
/// The core reads 65,536 bytes, and the stamp needs some of them.
pub const MOST_BYTES: usize = 60_000;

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
    if let Some(body) = words.next() {
        if body.is_empty() || body.starts_with(' ') {
            return Err("there is a space too many before the body".into());
        }
        if method == "GET" {
            return Err("a GET has no body".into());
        }
    }
    pieces(template)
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
            about.push(line[1..].trim().to_string());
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
    rule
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
    fn points_out_mistakes() {
        for bad in [
            "allow GET /a", "allow get /a\n", "allow GET a\n", "allow GET //a\n", "allow GET /{ID}\n", "allow GET /{1..0}\n",
            "allow GET /{1..05}\n", "allow GET /{1..1000000000000001}\n", "allow GET /{id\n", "allow GET /{id}-x\n",
            "allow GET /{id}{id}\n", "allow GET /{1..5}0\n", "allow GET /a b\n", "allow GET /a\r\n", "alow GET /a\n", " allow GET /a\n",
            "show a\n", "show {number}\n", "show \"n\": {id}\n", "show \"n\": {number} x\n",
        ] {
            assert_eq!(read(bad.as_bytes()).problems.len(), 1, "{bad:?}");
        }
        assert!(read(b"\n# \xc3\xa9\nallow POST /a {{\"n\":{1..9}}\n").problems.is_empty());
    }
}
