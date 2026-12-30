//! The front: lets an AI agent use the gate through MCP, over standard input and output.
//!
//! It runs as the agent's own user and has no rights of its own: whatever it may do, the agent may do without it. It
//! asks the gate for the agent's rule, and offers one tool for each `allow` line.
//!
//! usage: tellerslot-mcp SOCKET
//! It drops the calls that still wait when its input ends.

use serde_json::{Map, Value, json};
use std::io::{BufRead, ErrorKind::{BrokenPipe, ConnectionReset}, Read, Write};
use std::os::unix::net::UnixStream;
use std::sync::{Mutex, mpsc};
use std::time::Duration;
use tellerslot_rules::{Allow, Piece};

/// The versions of the protocol that work the same way for what is used here.
const VERSIONS: [&str; 4] = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"];

const NOT_KNOWN: &str = "It isn't known whether the service got this request. Check before you send it again.";

/// With an id, a cancelled call hangs up, and then the gate sends nothing if the request still waits there.
fn ask(socket: &str, line: &str, id: Option<&Value>) -> Result<String, String> {
    let mut stream = UnixStream::connect(socket).map_err(|e| format!("Nothing was sent, as the gate can't be reached at {socket}: {e}"))?;
    let later = |e: std::io::Error| format!("The gate gave no answer: {e}. {NOT_KNOWN}");
    stream.set_read_timeout(Some(Duration::from_secs(600))).map_err(later)?;
    if let (Some(id), Ok(mut seen)) = (id, SEEN.lock()) {
        if seen.is_dropped(id) {
            return Err("Nothing was sent, as this call was cancelled.".into());
        }
        seen.current = stream.try_clone().ok().map(|it| (id.clone(), it));
    }
    // A gate that answers before it has read the request, as one that is busy does, has left an answer all the same.
    let has_left = |e: &std::io::Error| matches!(e.kind(), BrokenPipe | ConnectionReset);
    stream.write_all(line.as_bytes()).or_else(|e| if has_left(&e) { Ok(()) } else { Err(later(e)) })?;
    let mut answer = Vec::new();
    stream.read_to_end(&mut answer).or_else(|e| if has_left(&e) && answer.ends_with(b"\n") { Ok(0) } else { Err(later(e)) })?;
    Ok(String::from_utf8_lossy(&answer).into_owned())
}

struct Tool {
    name: String,
    allow: Allow,
    /// One for each hole.
    names: Vec<String>,
}

fn words_of(text: &str) -> Vec<&str> {
    text.split(|c: char| !c.is_ascii_alphanumeric() && c != '_').filter(|it| !it.is_empty()).collect()
}

/// The name, or the name with a number after it if it is taken.
fn unused(taken: &[String], name: &str) -> String {
    if !taken.iter().any(|it| it == name) {
        return name.into();
    }
    (2..).map(|n| format!("{name}_{n}")).find(|it| !taken.contains(it)).unwrap_or_default()
}

fn tools(rule: &[u8]) -> Vec<Tool> {
    let mut all: Vec<Tool> = Vec::new();
    for allow in tellerslot_rules::read(rule).allows {
        // A hole is named after the word before it, as in `amount={1..5000}`, `id=eq.{id}` or `/refunds/{id}`.
        let mut names: Vec<String> = Vec::new();
        let mut before = "";
        for piece in &allow.pieces {
            match piece {
                Piece::Text(text) => before = text,
                _ => {
                    let part = before.trim_end_matches(['/', ' ', ':', '"']).rsplit(['/', '&', '?', ',', ' ']).next().unwrap_or("");
                    let word = words_of(part).first().copied().unwrap_or("value");
                    let one = word.strip_suffix('s').filter(|it| before.ends_with('/') && it.len() > 2 && !it.ends_with(['s', 'e', 'u']));
                    let one = one.or_else(|| word.strip_suffix("es").filter(|it| before.ends_with('/') && it.ends_with(['s', 'x', 'h'])));
                    names.push(unused(&names, one.unwrap_or(word)));
                }
            }
        }
        let start = allow.template.splitn(3, ' ').take(2).collect::<Vec<_>>().join(" ");
        let start = start.replace("{id}", " ").to_lowercase();
        let name: String = words_of(&start).join("_").chars().take(50).collect();
        let taken: Vec<String> = all.iter().map(|it| it.name.clone()).collect();
        all.push(Tool { name: unused(&taken, &name), allow, names });
    }
    all
}

fn describe(tool: &Tool) -> Value {
    let mut fields = Map::new();
    let holes = tool.allow.pieces.iter().filter(|it| !matches!(it, Piece::Text(_)));
    for (name, hole) in tool.names.iter().zip(holes) {
        let kind = match hole {
            Piece::UpTo(top) => json!({"type": "integer", "minimum": 1, "maximum": top}),
            _ => json!({"type": "string", "pattern": "^[A-Za-z0-9_-]+$"}),
        };
        fields.insert(name.clone(), kind);
    }
    let about = if tool.allow.about.is_empty() { String::new() } else { format!("{}\n", tool.allow.about) };
    let mut names = tool.names.iter();
    let sends = tool.allow.filled(|_| format!("<{}>", names.next().map_or("", String::as_str)));
    json!({
        "name": tool.name,
        "description": format!("{about}Sends: {sends}\nThe service's key is added on the way, and never shown. Requests are recorded."),
        "inputSchema": {"type": "object", "properties": fields, "required": tool.names, "additionalProperties": false},
        "annotations": {"readOnlyHint": tool.allow.template.starts_with("GET ")},
    })
}

fn call(socket: &str, id: &Value, all: &[Tool], tool: &Tool, given: &Value) -> Result<String, String> {
    let none = Map::new();
    let given = given.as_object().unwrap_or(&none);
    if let Some(extra) = given.keys().find(|it| !tool.names.contains(it)) {
        return Err(format!("this tool has no argument {extra}, so nothing was sent"));
    }
    let mut values = Vec::new();
    for name in &tool.names {
        values.push(match given.get(name) {
            Some(Value::String(it)) => it.clone(),
            // 500.0 is a whole number too.
            Some(Value::Number(it)) => match it.as_f64() {
                Some(whole) if it.is_f64() && whole.fract() == 0.0 && whole.abs() < 1e15 => format!("{whole:.0}"),
                _ => it.to_string(),
            },
            Some(_) => return Err(format!("{name} has to be text or a number, so nothing was sent")),
            None => return Err(format!("{name} is missing, so nothing was sent")),
        });
    }
    let mut values = values.into_iter();
    let line = tool.allow.filled(|_| values.next().unwrap_or_default());
    // The core matches a request with every line of the rule. This tool only stands for its own.
    if !tool.allow.fits(&line) && all.iter().any(|it| it.allow.fits(&line)) {
        return Err("these arguments don't fit this tool, so nothing was sent".into());
    }
    // A newline would only make it unreadable, but say so here. The core refuses and records all else that doesn't fit.
    if line.contains(|c: char| !(' '..='~').contains(&c)) {
        return Err("only plain ASCII letters can be sent, so nothing was sent".into());
    }
    ask(socket, &(line + "\n"), Some(id))
}

fn explain(answer: &str) -> (String, bool) {
    let more = match answer.lines().next().unwrap_or("") {
        "refused" => "The rule doesn't allow this request, so nothing was sent. If it is needed, a person has to do it. Don't look for another way, such as several smaller requests.",
        "unreadable" => "The request can't be read, so nothing was sent.",
        "over the daily limit" => "Nothing was sent. The limit starts again at midnight UTC.",
        "too many requests at once" => "Nothing was sent. Try again after the others are done.",
        "not sent" => "Nothing was sent. The gate has a problem, such as a mistake in its rule. A person has to look at its journal.",
        "you are not an agent here" => "This Linux user isn't in the gate's list of agents.",
        "could not finish" => NOT_KNOWN,
        "no status" => "The service gave no reply that could be read. It isn't known whether it got this request. Check before you send it again.",
        "" => return (format!("The gate closed the connection. {NOT_KNOWN}"), true),
        line => {
            let is_good = line.starts_with("status 2");
            return (answer.trim_end().into(), !is_good);
        }
    };
    (format!("{}\n{more}", answer.trim_end()), true)
}

/// The agent's tools now, by the gate.
fn tools_now(socket: &str) -> Result<Vec<Tool>, (i64, String)> {
    let rule = ask(socket, "rule\n", None).map_err(|e| (-32603, e))?;
    // Any other answer of the gate, such as `not sent`, is no rule.
    if rule.is_empty() {
        return Err((-32603, "The gate gave no rule. Either its file is empty, or the gate has stopped.".into()));
    }
    if !tellerslot_rules::read(rule.as_bytes()).problems.is_empty() {
        return Err((-32603, explain(&rule).0));
    }
    Ok(tools(rule.as_bytes()))
}

/// `listed` is what the agent was last told about each tool: its name, and what it sends.
fn respond(socket: &str, listed: &mut Vec<(String, String)>, message: &Value) -> Result<Value, (i64, String)> {
    let params = &message["params"];
    match message["method"].as_str().unwrap_or("") {
        "initialize" => {
            let wanted = params["protocolVersion"].as_str().unwrap_or("");
            let version = VERSIONS.iter().find(|it| **it == wanted).unwrap_or(&VERSIONS[0]);
            Ok(json!({
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": true}},
                "serverInfo": {"name": "tellerslot", "version": env!("CARGO_PKG_VERSION")},
            }))
        }
        "ping" => Ok(json!({})),
        "tools/list" => {
            let all = tools_now(socket)?;
            *listed = all.iter().map(|it| (it.name.clone(), it.allow.template.clone())).collect();
            Ok(json!({"tools": all.iter().map(describe).collect::<Vec<_>>()}))
        }
        "tools/call" => {
            let all = tools_now(socket)?;
            let name = params["name"].as_str().unwrap_or("");
            let tool = all.iter().find(|it| it.name == name).ok_or((-32602, format!("there is no tool {name}")))?;
            if listed.iter().any(|(name, template)| *name == tool.name && *template != tool.allow.template) {
                say(&json!({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}));
                return Err((-32602, format!("the rule has changed, and {name} is another tool now. Nothing was sent. List the tools again")));
            }
            let (text, is_error) = call(socket, &message["id"], &all, tool, &params["arguments"]).map_or_else(|e| (e, true), |it| explain(&it));
            Ok(json!({"content": [{"type": "text", "text": text}], "isError": is_error}))
        }
        other => Err((-32601, format!("there is no method {other}"))),
    }
}

/// What the reader has seen while the worker was busy.
struct Seen {
    cancelled: Vec<Value>,
    has_ended: bool,
    /// The call that is with the gate now.
    current: Option<(Value, UnixStream)>,
}

impl Seen {
    /// Whether nobody waits for this call any more. The client may well make it again, so it must not be sent.
    fn is_dropped(&self, id: &Value) -> bool {
        self.has_ended || self.cancelled.contains(id)
    }

    fn hang_up(&self) {
        if let Some((_, stream)) = self.current.as_ref().filter(|it| self.is_dropped(&it.0)) {
            let _ = stream.shutdown(std::net::Shutdown::Both);
        }
    }
}

struct Front {
    socket: String,
    listed: Vec<(String, String)>,
}

static SEEN: Mutex<Seen> = Mutex::new(Seen { cancelled: Vec::new(), has_ended: false, current: None });


fn say(reply: &Value) {
    let mut out = std::io::stdout().lock();
    if writeln!(out, "{reply}").and_then(|()| out.flush()).is_err() {
        std::process::exit(0);
    }
}

/// A notification gets no reply.
fn reply_to(front: &mut Front, message: &Value) -> Option<Value> {
    let id = message.get("id")?;
    let is_call = message["method"] == "tools/call";
    let is_dropped = || is_call && SEEN.lock().is_ok_and(|seen| seen.is_dropped(id));
    if is_dropped() {
        return None;
    }
    let result = respond(&front.socket, &mut front.listed, message);
    if is_dropped() {
        return None;
    }
    Some(match result {
        Ok(result) => json!({"jsonrpc": "2.0", "id": id, "result": result}),
        Err((code, text)) => json!({"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": text}}),
    })
}

/// Answers one at a time, in order.
fn work(mut front: Front, messages: mpsc::Receiver<Value>) {
    for message in messages {
        let reply = match message {
            // Older versions of the protocol may send several at once.
            Value::Array(all) => {
                let replies: Vec<Value> = all.iter().filter_map(|it| reply_to(&mut front, it)).collect();
                (!replies.is_empty()).then_some(Value::Array(replies))
            }
            message => reply_to(&mut front, &message),
        };
        if let Some(reply) = reply {
            say(&reply);
        }
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let [_, socket] = &args[..] else {
        eprintln!("usage: tellerslot-mcp SOCKET");
        std::process::exit(2)
    };
    let (sender, messages) = mpsc::channel();
    let front = Front { socket: socket.clone(), listed: Vec::new() };
    let worker = std::thread::spawn(move || work(front, messages));
    for line in std::io::stdin().lock().split(b'\n') {
        let Ok(line) = line else { break };
        let line = String::from_utf8_lossy(&line);
        if line.trim().is_empty() {
            continue;
        }
        let Ok(message) = serde_json::from_str::<Value>(&line) else {
            say(&json!({"jsonrpc": "2.0", "id": null, "error": {"code": -32700, "message": "this is not JSON"}}));
            continue;
        };
        // These two can't wait until a slow call is done.
        if message["method"] == "ping" && message.get("id").is_some() {
            say(&json!({"jsonrpc": "2.0", "id": message["id"], "result": {}}));
        } else if message["method"] == "notifications/cancelled" {
            if let Ok(mut seen) = SEEN.lock() {
                seen.cancelled.push(message["params"]["requestId"].clone());
                seen.hang_up();
            }
        } else if sender.send(message).is_err() {
            break;
        }
    }
    if let Ok(mut seen) = SEEN.lock() {
        seen.has_ended = true;
        seen.hang_up();
    }
    drop(sender);
    let _ = worker.join();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_the_arguments() {
        for (line, names) in [
            ("POST /v1/refunds payment_intent={id}&amount={1..5}", "payment_intent amount"), ("GET /v1/refunds/{id}", "refund"),
            ("GET /a?customer_id=eq.{id}&id=eq.{id}", "customer_id id"), ("GET /addresses/{id}/boxes/{id}", "address box"),
            ("POST /a {{\"n\":{1..5},\"to\":\"{id}\"}", "n to"), ("GET /s/{id}/status/{id}/s/{id}", "s status s_2"), ("GET /invoices/{id}", "invoices"),
            ("POST /a {{\"to\": \"{id}\", \"n\": {1..5}}", "to n"),
        ] {
            assert_eq!(tools(format!("allow {line}\n").as_bytes())[0].names.join(" "), names, "{line}");
        }
    }
}
