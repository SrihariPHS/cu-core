//! A small D-Bus client made for one job: asking an app thousands of tiny questions quickly. Calls are sent in a
//! window of many at once and matched to replies by serial number, all on one thread. General libraries wake every
//! waiting call for every reply, which costs more than the answers do.
use std::collections::HashMap;
use std::io::{ErrorKind, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::UnixStream;
use std::rc::Rc;
use std::time::{Duration, Instant};

const WINDOW: usize = 96;

#[derive(Clone, Debug, PartialEq)]
pub enum V { Null, S(String), I(i64), D(f64), B(bool), A(Vec<V>) }
impl V {
    pub fn str(&self) -> &str { if let V::S(s) = self { s } else { "" } }
    pub fn int(&self) -> i64 { match self { V::I(i) => *i, V::D(d) => *d as i64, V::B(b) => *b as i64, _ => 0 } }
    pub fn num(&self) -> Option<f64> { match self { V::D(d) => Some(*d), V::I(i) => Some(*i as f64), _ => None } }
    pub fn yes(&self) -> bool { matches!(self, V::B(true)) }
    pub fn list(&self) -> &[V] { if let V::A(a) = self { a } else { &[] } }
    pub fn at(&self, i: usize) -> &V { self.list().get(i).unwrap_or(&V::Null) }
}

#[derive(Clone, Debug)]
pub enum Arg { S(String), I(i32), U(u32), B(bool), Var(Box<Arg>), D(f64) }
impl Arg {
    fn signature(&self) -> &'static str { match self { Arg::S(_) => "s", Arg::I(_) => "i", Arg::U(_) => "u", Arg::B(_) => "b", Arg::Var(_) => "v", Arg::D(_) => "d" } }
    fn write(&self, b: &mut Vec<u8>) {
        match self {
            Arg::S(s) => string(b, s),
            Arg::I(i) => { pad(b, 4); b.extend(i.to_le_bytes()) }
            Arg::U(u) => { pad(b, 4); b.extend(u.to_le_bytes()) }
            Arg::B(v) => { pad(b, 4); b.extend((*v as u32).to_le_bytes()) }
            Arg::D(d) => { pad(b, 8); b.extend(d.to_le_bytes()) }
            Arg::Var(v) => { signature(b, v.signature()); v.write(b) }
        }
    }
}

#[derive(Clone, Debug)]
pub struct Call { pub to: Rc<str>, pub path: Rc<str>, pub interface: &'static str, pub member: &'static str, pub args: Vec<Arg> }

#[derive(Clone, Debug, PartialEq)]
pub enum Fail { Timeout, Gone(String), Error(String) }

fn pad(b: &mut Vec<u8>, n: usize) { while b.len() % n != 0 { b.push(0) } }
fn string(b: &mut Vec<u8>, s: &str) { pad(b, 4); b.extend((s.len() as u32).to_le_bytes()); b.extend(s.as_bytes()); b.push(0) }
fn signature(b: &mut Vec<u8>, s: &str) { b.push(s.len() as u8); b.extend(s.as_bytes()); b.push(0) }

fn encode(serial: u32, c: &Call) -> Vec<u8> {
    let mut body = vec![];
    for a in &c.args { a.write(&mut body); }
    let mut m = vec![b'l', 1, 0, 1];
    m.extend((body.len() as u32).to_le_bytes());
    m.extend(serial.to_le_bytes());
    let mut fields = vec![];
    // The array of fields starts at offset 16, which is a multiple of 8, so padding inside it works out by itself.
    for (code, sig, value) in [(1u8, "o", &*c.path), (2, "s", c.interface), (3, "s", c.member), (6, "s", &*c.to)] {
        pad(&mut fields, 8); fields.push(code); signature(&mut fields, sig); string(&mut fields, value);
    }
    if !c.args.is_empty() { pad(&mut fields, 8); fields.push(8); signature(&mut fields, "g"); signature(&mut fields, &c.args.iter().map(|a| a.signature()).collect::<String>()); }
    m.extend((fields.len() as u32).to_le_bytes());
    m.extend(fields);
    pad(&mut m, 8);
    m.extend(body);
    m
}

/// Reads values. Every read is checked: the bytes come from other programs.
struct Reader<'a> { b: &'a [u8], at: usize }
impl<'a> Reader<'a> {
    fn align(&mut self, n: usize) { self.at = self.at.next_multiple_of(n) }
    fn take(&mut self, n: usize) -> Option<&'a [u8]> { let s = self.b.get(self.at..self.at.checked_add(n)?)?; self.at += n; Some(s) }
    fn u32(&mut self) -> Option<u32> { self.align(4); Some(u32::from_le_bytes(self.take(4)?.try_into().ok()?)) }
    fn text(&mut self, len: usize) -> Option<String> { let s = String::from_utf8_lossy(self.take(len)?).into_owned(); self.take(1)?; Some(s) }
    fn sig(&mut self) -> Option<String> { let n = self.take(1)?[0] as usize; self.text(n) }

    fn value(&mut self, sig: &mut &'a [u8], depth: usize) -> Option<V> {
        if depth > 32 { return None; }
        let (&c, rest) = sig.split_first()?;
        *sig = rest;
        Some(match c {
            b'y' => V::I(self.take(1)?[0] as i64),
            b'b' => V::B(self.u32()? != 0),
            b'n' => { self.align(2); V::I(i16::from_le_bytes(self.take(2)?.try_into().ok()?) as i64) }
            b'q' => { self.align(2); V::I(u16::from_le_bytes(self.take(2)?.try_into().ok()?) as i64) }
            b'i' => V::I(self.u32()? as i32 as i64),
            b'u' | b'h' => V::I(self.u32()? as i64),
            b'x' | b't' => { self.align(8); V::I(i64::from_le_bytes(self.take(8)?.try_into().ok()?)) }
            b'd' => { self.align(8); V::D(f64::from_le_bytes(self.take(8)?.try_into().ok()?)) }
            b's' | b'o' => { let n = self.u32()? as usize; V::S(self.text(n)?) }
            b'g' => V::S(self.sig()?),
            b'v' => { let s = self.sig()?; let mut inner = Reader { b: self.b, at: self.at }; let v = inner.value(&mut s.as_bytes(), depth + 1)?; self.at = inner.at; v }
            b'(' | b'{' => {
                self.align(8);
                let mut out = vec![];
                while !matches!(sig.first()?, b')' | b'}') { out.push(self.value(sig, depth + 1)?); }
                *sig = &sig[1..];
                V::A(out)
            }
            b'a' => {
                let n = self.u32()? as usize;
                self.align(match sig.first()? { b'(' | b'{' | b'x' | b't' | b'd' => 8, b'n' | b'q' => 2, b'y' | b'g' | b'v' => 1, _ => 4 });
                let end = self.at.checked_add(n).filter(|e| *e <= self.b.len())?;
                let (element, after) = sig.split_at(one(sig)?);
                let mut out = vec![];
                while self.at < end { out.push(self.value(&mut &element[..], depth + 1)?); }
                *sig = after;
                V::A(out)
            }
            _ => return None,
        })
    }
}
/// Length of the first complete type in a signature.
fn one(s: &[u8]) -> Option<usize> {
    match s.first()? {
        b'a' => Some(1 + one(&s[1..])?),
        b'(' | b'{' => { let mut depth = 0; for (i, c) in s.iter().enumerate() { match c { b'(' | b'{' => depth += 1, b')' | b'}' => { depth -= 1; if depth == 0 { return Some(i + 1); } } _ => {} } } None }
        _ => Some(1),
    }
}

struct Message { kind: u8, reply_to: u32, sender: String, error: String, body: V }

fn decode(m: &[u8]) -> Option<Message> {
    let mut r = Reader { b: m, at: 12 };
    let fields = r.value(&mut &b"a(yv)"[..], 0)?;
    let get = |code: i64| fields.list().iter().find(|f| f.at(0).int() == code).map(|f| f.at(1));
    r.align(8);
    // Alignment inside the body counts from its own start, which is on a multiple of 8 anyway.
    let sig = get(8).map(|s| s.str().to_string()).unwrap_or_default();
    let (mut left, mut values) = (sig.as_bytes(), vec![]);
    let mut body = Reader { b: r.b, at: r.at };
    while !left.is_empty() { values.push(body.value(&mut left, 0)?); }
    Some(Message { kind: m[1], reply_to: get(5).map_or(0, |v| v.int() as u32), sender: get(7).map_or(String::new(), |v| v.str().into()), error: get(4).map_or(String::new(), |v| v.str().into()),
        body: if values.len() == 1 { values.pop().unwrap() } else { V::A(values) } })
}

pub struct Bus {
    stream: UnixStream, serial: u32, buffer: Vec<u8>, start: usize,
    /// When each app last said that something on its screen changed.
    pub heard: HashMap<String, Instant>,
}

impl Bus {
    /// `address` as in DBUS_SESSION_BUS_ADDRESS: "unix:path=/run/user/1000/bus,guid=..." or an abstract socket.
    pub fn connect(address: &str) -> Result<Bus, String> {
        let mut last = format!("unsupported D-Bus address {address}");
        for one in address.split(';') {
            let Some(parts) = one.strip_prefix("unix:") else { continue };
            let part = |k: &str| parts.split(',').find_map(|p| p.strip_prefix(k)).map(str::to_string);
            let stream = if let Some(p) = part("path=") { UnixStream::connect(&p) } else if let Some(a) = part("abstract=") {
                use std::os::linux::net::SocketAddrExt;
                std::os::unix::net::SocketAddr::from_abstract_name(a.as_bytes()).and_then(|a| UnixStream::connect_addr(&a))
            } else { continue };
            match stream.map_err(|e| e.to_string()).and_then(Bus::greet) { Ok(b) => return Ok(b), Err(e) => last = format!("{one}: {e}") }
        }
        Err(last)
    }

    fn greet(mut stream: UnixStream) -> Result<Bus, String> {
        let io = |e: std::io::Error| e.to_string();
        stream.set_read_timeout(Some(Duration::from_secs(3))).map_err(io)?;
        let uid: String = unsafe { libc::getuid() }.to_string().bytes().map(|b| format!("{b:02x}")).collect();
        stream.write_all(format!("\0AUTH EXTERNAL {uid}\r\n").as_bytes()).map_err(io)?;
        let mut answer = vec![];
        while !answer.ends_with(b"\r\n") { let mut b = [0]; if stream.read(&mut b).map_err(io)? == 0 || answer.len() > 4096 { return Err("closed".into()); } answer.push(b[0]); }
        if !answer.starts_with(b"OK") { return Err(format!("refused: {}", String::from_utf8_lossy(&answer).trim())); }
        stream.write_all(b"BEGIN\r\n").map_err(io)?;
        let mut bus = Bus { stream, serial: 0, buffer: vec![], start: 0, heard: HashMap::new() };
        bus.driver("Hello", vec![]).map_err(|e| format!("{e:?}"))?;
        Ok(bus)
    }

    pub fn driver(&mut self, member: &'static str, args: Vec<Arg>) -> Result<V, Fail> {
        self.call(Call { to: "org.freedesktop.DBus".into(), path: "/org/freedesktop/DBus".into(), interface: "org.freedesktop.DBus", member, args }, 3000)
    }

    pub fn call(&mut self, c: Call, ms: u64) -> Result<V, Fail> { self.batch(&[c], ms).pop().unwrap() }

    /// All answers, in the order asked. `ms` is how long to wait without hearing anything at all.
    pub fn batch(&mut self, calls: &[Call], ms: u64) -> Vec<Result<V, Fail>> {
        let mut out: Vec<Result<V, Fail>> = vec![Err(Fail::Timeout); calls.len()];
        let first = self.serial + 1;
        let (mut sent, mut answered) = (0, 0);
        let mut quiet = Instant::now();
        while answered < calls.len() {
            // Refill once half the window is free, so writes stay large and few.
            if sent < calls.len() && sent - answered <= WINDOW / 2 {
                let mut bytes = vec![];
                while sent < calls.len() && sent - answered < WINDOW { self.serial += 1; bytes.extend(encode(self.serial, &calls[sent])); sent += 1; }
                if let Err(e) = self.stream.write_all(&bytes) { for o in &mut out[answered..] { *o = Err(Fail::Gone(e.to_string())); } return out; }
            }
            let left = Duration::from_millis(ms).saturating_sub(quiet.elapsed());
            match self.next(left) {
                Ok(Some(m)) if (m.kind == 2 || m.kind == 3) && m.reply_to >= first && ((m.reply_to - first) as usize) < sent => {
                    out[(m.reply_to - first) as usize] = if m.kind == 2 { Ok(m.body) } else {
                        let said = m.body.at(0).str().to_string();
                        let said = if said.is_empty() { m.body.str().to_string() } else { said };
                        Err(match m.error.as_str() {
                            "org.freedesktop.DBus.Error.ServiceUnknown" | "org.freedesktop.DBus.Error.NameHasNoOwner" | "org.freedesktop.DBus.Error.UnknownObject" => Fail::Gone(said),
                            "org.freedesktop.DBus.Error.NoReply" => Fail::Timeout,
                            _ => Fail::Error(said),
                        })
                    };
                    answered += 1;
                    quiet = Instant::now();
                }
                Ok(Some(_)) => {}
                Ok(None) => break,
                Err(e) => { for o in out.iter_mut().filter(|o| **o == Err(Fail::Timeout)) { *o = Err(Fail::Gone(e.clone())); } break; }
            }
        }
        out
    }

    /// The next message, or None when nothing arrived in time.
    fn next(&mut self, wait: Duration) -> Result<Option<Message>, String> {
        let end = Instant::now() + wait;
        loop {
            let have = &self.buffer[self.start..];
            if have.len() >= 16 {
                if have[0] != b'l' { return Err("an app answered in an unsupported byte order".into()); }
                let word = |i: usize| u32::from_le_bytes(have[i..i + 4].try_into().unwrap()) as usize;
                let size = (16 + word(12)).next_multiple_of(8) + word(4);
                if size > 1 << 27 { return Err("oversized message".into()); }
                if have.len() >= size {
                    let m = decode(&have[..size]);
                    self.start += size;
                    if self.start == self.buffer.len() { self.buffer.clear(); self.start = 0; }
                    let Some(m) = m else { continue };
                    if m.kind == 4 { self.heard.insert(m.sender.clone(), Instant::now()); }
                    return Ok(Some(m));
                }
            }
            if self.start > 1 << 20 { self.buffer.drain(..self.start); self.start = 0; }
            let left = end.saturating_duration_since(Instant::now());
            let mut p = libc::pollfd { fd: self.stream.as_raw_fd(), events: libc::POLLIN, revents: 0 };
            let ms = if left.is_zero() { 0 } else { left.as_millis().max(1) as i32 };
            if unsafe { libc::poll(&mut p, 1, ms) } <= 0 { if Instant::now() >= end { return Ok(None); } continue; }
            let old = self.buffer.len();
            self.buffer.resize(old + 65536, 0);
            match self.stream.read(&mut self.buffer[old..]) {
                Ok(0) => { self.buffer.truncate(old); return Err("the accessibility bus closed".into()); }
                Ok(n) => self.buffer.truncate(old + n),
                Err(e) if matches!(e.kind(), ErrorKind::Interrupted | ErrorKind::WouldBlock) => self.buffer.truncate(old),
                Err(e) => { self.buffer.truncate(old); return Err(e.to_string()); }
            }
        }
    }

    /// Take in signals for `wait`, or until one from `sender` arrives.
    pub fn listen(&mut self, wait: Duration, sender: &str) {
        let end = Instant::now() + wait;
        while let Ok(Some(m)) = self.next(end.saturating_duration_since(Instant::now())) { if m.kind == 4 && m.sender == sender { return; } }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_is_written_reads_back() {
        let c = Call { to: ":1.5".into(), path: "/a/b".into(), interface: "x.Y", member: "Go", args: vec![Arg::S("héllo".into()), Arg::I(-7), Arg::Var(Box::new(Arg::D(2.5))), Arg::B(true), Arg::U(9)] };
        let bytes = encode(3, &c);
        let m = decode(&bytes).unwrap();
        assert_eq!(m.body, V::A(vec![V::S("héllo".into()), V::I(-7), V::D(2.5), V::B(true), V::I(9)]));
    }

    #[test]
    fn broken_messages_are_refused_not_trusted() {
        let c = Call { to: ":1.5".into(), path: "/a".into(), interface: "x.Y", member: "Go", args: vec![Arg::S("text".into())] };
        let good = encode(1, &c);
        for i in 12..good.len() { for bad in [0u8, 0x7f, 0xff] { let mut b = good.clone(); b[i] = bad; let _ = decode(&b); } let _ = decode(&good[..i]); }
    }
}
