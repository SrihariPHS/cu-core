//! Leaving without ending anybody's app. An app of GTK 3 sends each key it gets to the accessibility registry, and reads its other
//! messages while it waits for the answer. When it reads there that the last program that uses its accessibility has gone, it frees the
//! list it is in the middle of, and crashes. That is every such app on the desktop, also one that no agent ever looked at and the user is
//! typing in. So our helper process uses it as well for as long as an agent is there, and goes at a moment when no key is on its way.
use crate::dbus::{Arg, Bus, Call, Fail};
use crate::linux::{accessibility, ROOT};
use crate::x11::X;
use std::time::{Duration, Instant};

const REGISTRY: &str = "org.a11y.atspi.Registry";

pub struct Stay { bus: Option<Bus>, other: Bus, tried: Instant }
impl Stay {
    pub fn new() -> Option<Stay> {
        let (mut bus, other) = (accessibility().ok()?, accessibility().ok()?);
        // Nothing is ever called this. Who asks to hear of anything at all counts as a user with every app.
        bus.call(Call { to: REGISTRY.into(), path: "/org/a11y/atspi/registry".into(), interface: REGISTRY, member: "RegisterEvent", args: vec![Arg::S("object:cu-core".into())] }, 3000).ok()?;
        Some(Stay { bus: Some(bus), other, tried: Instant::now() })
    }

    /// True when it is done. To be called again and again until then.
    pub fn leave(&mut self, x: Option<&mut X>) -> bool {
        if self.bus.is_none() { return true; }
        let ping = |to: &str| Call { to: to.into(), path: ROOT.into(), interface: "org.freedesktop.DBus.Peer", member: "Ping", args: vec![] };
        if self.tried > Instant::now() { return false; }
        let root = Call { to: REGISTRY.into(), path: ROOT.into(), interface: "org.a11y.atspi.Accessible", member: "GetChildren", args: vec![] };
        // Without the bus there is nothing to leave.
        let Ok(apps) = self.other.call(root, 1000) else { return true };
        let apps: Vec<Call> = apps.list().iter().map(|a| ping(a.at(0).str())).collect();
        let Stay { bus, other, tried } = self;
        // An app that waits for the registry gets its answer before this one gets ours, and has gone on when it answers the second time.
        let mut settled = || (0..2).all(|_| other.call(ping(REGISTRY), 200).is_ok() && !other.batch(&apps, 200).contains(&Err(Fail::Timeout)));
        let Some(x) = x else { // On Wayland nobody tells us of the user's keys.
            if !settled() { *tried = Instant::now() + Duration::from_millis(200); return false; }
            *bus = None;
            return true;
        };
        if !x.keys_done() { return false; }
        if !settled() { *tried = Instant::now() + Duration::from_millis(200); return false; }
        // Keys wait while the server is ours, so the next one comes after the news.
        x.without_keys(|| { *bus = None; other.batch(&apps, 50); })
    }
}
