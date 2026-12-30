//! The front: lets an AI agent use the gate through MCP, over standard input and output.
//!
//! It runs as the agent's own user and has no rights of its own: whatever it may do, the agent may do without it. It
//! asks the gate for the agent's rule, and offers one tool for each `allow` line.
//!
//! usage: tellerslot-mcp SOCKET

use serde_json::{Map, Value, json};
use std::io::{BufRead, Read, Write};
use std::os::unix::net::UnixStream;
use std::time::Duration;
use tellerslot_rules::{Allow, Piece};

/// The versions of the protocol that work the same way for what is used here.
const VERSIONS: [&str; 4] = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"];

fn ask(socket: &str, line: &str) -> Result<String, String> {
    let gate = |e: std::io::Error| format!("can't reach the gate at {socket}: {e}");
    let mut stream = UnixStream::connect(socket).map_err(gate)?;
    stream.set_read_timeout(Some(Duration::from_secs(600))).map_err(gate)?;
    stream.write_all(line.as_bytes()).map_err(gate)?;
    let mut answer = Vec::new();
    stream.read_to_end(&mut answer).map_err(gate)?;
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
        // A hole is named after the word before it, as in `amount={1..5000}` or `/refunds/{id}`.
        let mut names: Vec<String> = Vec::new();
        let mut before = "";
        for piece in &allow.pieces {
            match piece {
                Piece::Text(text) => before = text,
                _ => {
                    let word = words_of(before).last().copied().unwrap_or("value");
                    let word = if before.ends_with('/') { word.strip_suffix('s').unwrap_or(word) } else { word };
                    names.push(unused(&names, word));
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
    json!({
        "name": tool.name,
        "description": format!("{about}Sends: {}\nThe service's key is added on the way, and never shown. Every request is recorded.", tool.allow.template),
        "inputSchema": {"type": "object", "properties": fields, "required": tool.names, "additionalProperties": false},
        "annotations": {"readOnlyHint": tool.allow.template.starts_with("GET ")},
    })
}

fn call(socket: &str, tool: &Tool, given: &Value) -> Result<String, String> {
    let mut line = String::new();
    let mut names = tool.names.iter();
    for piece in &tool.allow.pieces {
        if let Piece::Text(text) = piece {
            line += text;
            continue;
        }
        let name = names.next().ok_or("the rule changed")?;
        match &given[name.as_str()] {
            Value::String(it) => line += it,
            Value::Number(it) => line += &it.to_string(),
            _ => return Err(format!("{name} is missing")),
        }
    }
    // The core checks everything else. A newline would only make it unreadable, but say so here.
    if line.contains(|c: char| !(' '..='~').contains(&c)) {
        return Err("only plain ASCII letters can be sent".into());
    }
    ask(socket, &(line + "\n"))
}

fn explain(answer: &str) -> (String, bool) {
    let more = match answer.lines().next().unwrap_or("") {
        "refused" => "The rule doesn't allow this request, so nothing was sent. If it is needed, a person has to do it. Don't look for another way, such as several smaller requests.",
        "unreadable" => "The request can't be read, so nothing was sent.",
        "over the daily limit" => "Nothing was sent. The limit starts again at midnight UTC.",
        "too many requests at once" => "Nothing was sent. Try again after the others are done.",
        "you are not an agent here" => "This Linux user isn't in the gate's list of agents.",
        "could not finish" => "It isn't known whether the service got this request. Check before you send it again.",
        "no status" => "The service gave no reply that could be read. It isn't known whether it got this request. Check before you send it again.",
        "" => "The gate closed the connection.",
        line => {
            let is_good = line.starts_with("status 2") || line.starts_with("status 3");
            return (answer.trim_end().into(), !is_good);
        }
    };
    (format!("{}\n{more}", answer.trim_end()), true)
}

fn respond(socket: &str, message: &Value) -> Result<Value, (i64, String)> {
    let params = &message["params"];
    let rule = || ask(socket, "rule\n").map_err(|e| (-32603, e));
    match message["method"].as_str().unwrap_or("") {
        "initialize" => {
            let wanted = params["protocolVersion"].as_str().unwrap_or("");
            let version = VERSIONS.iter().find(|it| **it == wanted).unwrap_or(&VERSIONS[0]);
            Ok(json!({
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "tellerslot", "version": env!("CARGO_PKG_VERSION")},
            }))
        }
        "ping" => Ok(json!({})),
        "tools/list" => Ok(json!({"tools": tools(rule()?.as_bytes()).iter().map(describe).collect::<Vec<_>>()})),
        "tools/call" => {
            let all = tools(rule()?.as_bytes());
            let name = params["name"].as_str().unwrap_or("");
            let tool = all.iter().find(|it| it.name == name).ok_or((-32602, format!("there is no tool {name}")))?;
            let (text, is_error) = call(socket, tool, &params["arguments"]).map_or_else(|e| (e, true), |it| explain(&it));
            Ok(json!({"content": [{"type": "text", "text": text}], "isError": is_error}))
        }
        other => Err((-32601, format!("there is no method {other}"))),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let [_, socket] = &args[..] else {
        eprintln!("usage: tellerslot-mcp SOCKET");
        std::process::exit(2)
    };
    let mut out = std::io::stdout();
    for line in std::io::stdin().lock().lines() {
        let Ok(line) = line else { return };
        if line.trim().is_empty() {
            continue;
        }
        let reply = match serde_json::from_str::<Value>(&line) {
            Err(_) => json!({"jsonrpc": "2.0", "id": null, "error": {"code": -32700, "message": "this is not JSON"}}),
            // A notification gets no reply.
            Ok(message) if message.get("id").is_none() => continue,
            Ok(message) => match respond(socket, &message) {
                Ok(result) => json!({"jsonrpc": "2.0", "id": message["id"], "result": result}),
                Err((code, text)) => json!({"jsonrpc": "2.0", "id": message["id"], "error": {"code": code, "message": text}}),
            },
        };
        if writeln!(out, "{reply}").and_then(|()| out.flush()).is_err() {
            return;
        }
    }
}
