//! Turning a tree into what the agent reads: one short line per useful element, stable ids, and what changed.
use crate::platform::{Check, Node, Point};
use std::{collections::{HashMap, HashSet}, hash::Hash};

#[derive(Clone, Debug)]
pub enum Target<E> { El(E), Spot(Point) }

/// What a step needs from the thing it names: a "Tulip" to write in is not the button "Add Tulip", nor a check box "Tulip".
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Need { Any, Value, Switch, Either }

#[derive(Clone, Debug)]
pub struct Entry<E> {
    pub id: String, // empty for notes ("# window ...")
    pub text: String,
    pub role: &'static str,
    pub label: String,
    pub value: String,
    pub target: Option<Target<E>>,
    pub cells: Vec<E>,
    /// Of a row whose table names its columns: what each cell is called, "Water, February".
    pub places: Vec<String>,
    pub enabled: bool,
    pub focused: bool,
    pub expanded: Option<bool>,
}
impl<E> Entry<E> {
    pub fn note(text: String) -> Self { Entry { id: String::new(), text, role: "", label: String::new(), value: String::new(), target: None, cells: vec![], places: vec![], enabled: true, focused: false, expanded: None } }
    pub fn is_note(&self) -> bool { self.role.is_empty() }
    pub fn line(&self) -> String { if self.is_note() { self.text.clone() } else { format!("{} {}", self.id, self.text) } }
    /// Its line explains what it is; that is not text on the screen.
    pub fn is_bare_canvas(&self) -> bool { self.role == "Canvas" && self.label.is_empty() }
    pub fn is_control(&self) -> bool { is_control(self.role) }
    /// Its line, or the whole of a text the line has to cut short. `q` is in small letters, a line end written \n or as shown, ⏎.
    pub fn says(&self, q: &str) -> bool {
        if self.is_note() || self.is_bare_canvas() { return false; }
        let flat = |s: &str| s.to_lowercase().replace("\r\n", "\n").replace('⏎', "\n");
        let q = flat(q);
        flat(&self.text).contains(&q) || flat(&self.label).contains(&q) || flat(&self.value).contains(&q)
    }
    /// Holds text of its own that can be empty, whatever it is called.
    pub fn is_text(&self) -> bool { is_text(self.role) }
    /// Opened (true), closed, or nothing that opens.
    pub fn open(&self) -> Option<bool> { if self.text.contains(" (expanded)") { Some(true) } else if self.text.contains(" (collapsed)") { Some(false) } else { None } }
    pub fn fits(&self, need: Need) -> bool {
        let switch = matches!(self.role, "CheckBox" | "RadioButton" | "Switch" | "MenuItem") || self.open().is_some();
        let value = self.is_text() || matches!(self.role, "PopUpButton" | "MenuButton" | "Slider" | "Stepper" | "DateField" | "Row" | "Cell");
        match need { Need::Any => true, Need::Value => value, Need::Switch => switch, Need::Either => switch || value }
    }
}

#[derive(Clone, Debug)]
pub struct Screen<E> { pub entries: Vec<Entry<E>>, pub partial: bool, pub busy: bool, pub menu: bool, pub windows: Vec<u64> }
impl<E> Default for Screen<E> { fn default() -> Self { Screen { entries: vec![], partial: false, busy: false, menu: false, windows: vec![] } } }

pub fn is_control(role: &str) -> bool {
    matches!(role, "Button" | "TextField" | "TextArea" | "SearchField" | "CheckBox" | "RadioButton" | "Switch" | "PopUpButton" | "MenuButton" | "MenuItem"
        | "Link" | "Tab" | "Slider" | "ComboBox" | "DateField" | "Row" | "Cell" | "Stepper" | "DisclosureTriangle" | "Heading")
}
pub fn is_text(role: &str) -> bool { matches!(role, "TextField" | "TextArea" | "SearchField" | "ComboBox") }
fn wants_caption(role: &str) -> bool { is_text(role) || matches!(role, "PopUpButton" | "MenuButton" | "Slider" | "Stepper" | "DateField") }

pub fn holds_control<E>(nodes: &[Node<E>]) -> bool { nodes.iter().any(|n| is_control(n.role) || holds_control(&n.children)) }

/// Names in order, each once: an app can have dozens of windows with the same title.
pub fn tally(names: &[String]) -> String {
    const MOST: usize = 20;
    let mut order: Vec<(&String, usize)> = Vec::new();
    for n in names { match order.iter_mut().find(|o| o.0 == n) { Some(o) => o.1 += 1, None => order.push((n, 1)) } }
    let more = if order.len() > MOST { format!(" and {} more (all:true lists them)", order.len() - MOST) } else { String::new() };
    order.iter().take(MOST).map(|(n, c)| if *c > 1 { format!("{n} ×{c}") } else { n.to_string() }).collect::<Vec<_>>().join(", ") + &more
}

pub fn clip(s: &str, n: usize) -> String {
    let flat = s.replace('\n', "⏎");
    if flat.chars().count() > n { flat.chars().take(n).collect::<String>() + "…" } else { flat }
}

/// Prints trees into a screen. Ids are filled in afterwards by `Ids::assign`.
pub struct Printer<E> { pub screen: Screen<E>, last: String, pub title: String, headings: Vec<String>, web: usize }

/// The text of a row, printed as one line instead of one per cell.
#[derive(Default)]
struct RowText { columns: Vec<String>, cell: Vec<String>, column: usize, picture: String, places: bool }
impl RowText {
    fn name(&self) -> &str { self.columns.iter().chain(&self.cell).find(|s| !s.is_empty()).map_or("", |s| s) }
    /// An icon and the text beside it often say the same; two cells with the same number are two numbers.
    fn add(&mut self, s: String, picture: bool) {
        if self.cell.last() != Some(&s) && self.picture != s { self.cell.push(s.clone()); }
        self.picture = if picture { s } else { String::new() };
    }
    /// An empty cell keeps its place, or everything after it would seem to stand one column to the left.
    fn end(&mut self) { if self.cell.is_empty() && self.places { self.columns.push(String::new()); } self.columns.append(&mut self.cell); }
    fn line(&mut self) -> String {
        // A table that only places things on a page is mostly empty cells.
        if self.columns.len() < 3 || self.columns.iter().filter(|c| !c.is_empty()).count() * 2 < self.columns.len() { self.columns.retain(|c| !c.is_empty()); }
        while self.columns.last().is_some_and(|c| c.is_empty()) { self.columns.pop(); }
        self.columns.join(" | ")
    }
}

impl<E: Clone> Printer<E> {
    pub fn new() -> Self { Printer { screen: Screen::default(), last: String::new(), title: String::new(), headings: vec![], web: 0 } }
    pub fn note(&mut self, s: String) { self.screen.entries.push(Entry::note(s)); }

    pub fn show(&mut self, n: &Node<E>) { self.node(n, "", &mut None); }

    fn node(&mut self, n: &Node<E>, cell: &str, row: &mut Option<RowText>) {
        self.screen.menu |= n.role == "Menu";
        if n.role == "WebArea" { self.web += 1; self.part(n, cell, row); self.web -= 1; } else { self.part(n, cell, row) }
    }
    fn part(&mut self, n: &Node<E>, cell: &str, row: &mut Option<RowText>) {
        if self.web > 0 && n.role == "Window" {
            let name = clip(n.label.trim(), 60);
            self.note(format!("# a dialog is open on the page{}. Answer or close it before using what is behind it", if name.is_empty() { name } else { format!(": \"{name}\"") }));
        }
        let mut label = n.label.trim().to_string();
        if wants_caption(n.role) { label = label.trim_end_matches([':', ' ']).to_string(); }
        // Said twice is noise, but a box called "Colour" that holds "Colour" is not empty.
        let mut value = if n.value.trim() == label && !matches!(n.role, "PopUpButton" | "ComboBox" | "TextField" | "TextArea" | "SearchField") { String::new() } else { n.value.clone() };
        if n.role == "Text" && label.is_empty() { label = std::mem::take(&mut value); }
        if !is_control(n.role) && label == self.title { label.clear(); }

        // Inside a table row plain text joins the row's own line; anything you can operate keeps its own id.
        if let Some(columns) = row {
            if !n.focused && matches!(n.role, "Text" | "Image" | "Cell") {
                let s = clip(if value.is_empty() { &label } else { &value }, 80);
                if !s.is_empty() { columns.add(s, n.role == "Image"); }
                for c in &n.children { self.node(c, cell, row); }
                return;
            }
        }
        if n.role == "Table" { return self.table(n); }
        if n.role == "Row" { return self.row(n, n.row); }

        let control = is_control(n.role) && n.role != "Cell";
        if control && (wants_caption(n.role) || label.is_empty() && matches!(n.role, "Switch" | "CheckBox")) && row.is_none() {
            // A control that has no name of its own is known by the text just before it.
            if let Some(last) = self.screen.entries.last().filter(|e| e.role == "Text" && e.label.chars().count() <= 40) {
                let caption = last.label.trim_matches([':', ' ']).to_string();
                if label.is_empty() { label = caption.clone(); }
                if label.trim_matches([':', ' ']) == caption { self.screen.entries.pop(); }
            }
        }
        // A box in a table is known by where it stands: "Water, February".
        if let (true, Some(row)) = (label.is_empty() && wants_caption(n.role), row.as_ref()) {
            label = [row.name(), self.headings.get(row.column).map_or("", |h| h)].iter().filter(|s| !s.is_empty()).map(|s| clip(s, 60)).collect::<Vec<_>>().join(", ");
        }
        // A named box is worth a line only when it is itself the thing to click, not when it just holds other things.
        if n.role == "Group" && holds_control(&n.children) { label.clear(); value.clear(); }
        let shown = if label.is_empty() { &value } else { &label };
        let drawn = n.role == "Canvas" && label.is_empty();
        if (drawn || control || !label.is_empty() || !value.is_empty()) && (drawn || control || *shown != self.last) && !matches!(n.role, "Window" | "Cell") {
            let mut t = format!("{}{cell}", n.role);
            if !label.is_empty() { t += &format!(" \"{}\"", clip(&label, 160)); }
            match n.check { Some(Check::On) => t += " on", Some(Check::Off) => t += " off", Some(Check::Mixed) => t += " mixed", None => if !value.is_empty() { t += &format!(" = \"{}\"", clip(&value, 300)) } }
            if drawn { t += " (a screenshot shows it; words in it can be clicked by name)"; }
            if let Some((lo, hi)) = n.range { t += &format!(" [{lo}..{hi}]"); }
            if n.focused { t += " *focused"; if !n.selection.is_empty() { t += &format!(" (selected \"{}\")", clip(&n.selection, 60)); } }
            if n.selected { t += " *selected"; }
            match n.expanded { Some(true) => t += " (expanded)", Some(false) if n.role != "MenuItem" && n.role != "PopUpButton" => t += " (collapsed)", _ => {} }
            if !n.enabled { t += " (disabled)"; }
            self.last = shown.clone();
            self.screen.entries.push(Entry { id: "?".into(), text: t, role: n.role, label, value, target: Some(Target::El(n.el.clone())), cells: vec![], places: vec![], enabled: n.enabled, focused: n.focused, expanded: n.expanded });
        }
        for c in &n.children { self.node(c, cell, row); }
    }

    fn table(&mut self, n: &Node<E>) {
        if n.columns.iter().any(|c| !c.is_empty()) { self.note(format!("# columns: {}", n.columns.iter().enumerate().map(|(i, c)| format!("c{} {c}", i + 1)).collect::<Vec<_>>().join(" | "))); }
        let rows: Vec<_> = n.children.iter().filter(|c| c.role == "Row").collect();
        if let (Some(a), Some(b)) = (rows.first(), rows.last()) {
            if rows.len() < n.total_rows { self.note(format!("# rows {}-{} of {} (state with find searches all)", a.row, b.row, n.total_rows)); }
        }
        let outer = std::mem::replace(&mut self.headings, n.columns.clone());
        for c in &n.children { if c.role == "Row" { self.row(c, c.row) } else { self.node(c, "", &mut None) } }
        self.headings = outer;
    }

    fn row(&mut self, r: &Node<E>, number: usize) {
        let slot = self.screen.entries.len();
        self.screen.entries.push(Entry { id: "?".into(), text: String::new(), role: "Row", label: String::new(), value: String::new(),
            target: Some(Target::El(r.el.clone())), cells: r.children.iter().map(|c| c.el.clone()).collect(), places: vec![], enabled: r.enabled, focused: r.focused, expanded: r.expanded });
        let mut text = Some(RowText { places: r.children.iter().all(|c| c.role == "Cell"), ..Default::default() });
        for (i, c) in r.children.iter().enumerate() {
            if let Some(t) = &mut text { t.column = i; }
            self.node(c, &format!("[r{number},c{}]", i + 1), &mut text);
            if let Some(t) = &mut text { t.end(); }
        }
        let mut text = text.unwrap_or_default();
        // The first row of a table on a page says what its columns are.
        if self.web > 0 && self.headings.is_empty() && number <= 1 && self.screen.entries.len() == slot + 1 { self.headings = text.columns.clone(); }
        let name = text.name().to_string();
        let places = if name.is_empty() || self.headings.is_empty() { vec![] } else { (0..r.children.len()).map(|i| self.headings.get(i).filter(|h| !h.is_empty()).map_or(String::new(), |h| format!("{name}, {h}"))).collect() };
        let mut joined = text.line();
        if joined.is_empty() { joined = clip(&r.label, 160); }
        // The dot in front of an item of a list on a page is not part of its name.
        if let Some(rest) = joined.strip_prefix(['•', '◦', '▪']).filter(|_| self.web > 0) { joined = rest.trim_start().to_string(); }
        let mut t = format!("Row[r{number}]");
        if !joined.is_empty() { t += &format!(" \"{joined}\""); }
        if r.selected { t += " *selected"; }
        match r.expanded { Some(true) => t += " (expanded)", Some(false) => t += " (collapsed)", None => {} }
        self.last = joined.clone();
        let e = &mut self.screen.entries[slot]; e.text = t; e.label = joined; e.places = places;
    }
}

/// Same element, same id, for as long as the element exists. Elements an app rebuilds are matched by their looks.
pub struct Ids<E> { of: HashMap<E, String>, next: usize, pub known: HashMap<String, Entry<E>> }
impl<E> Default for Ids<E> { fn default() -> Self { Ids { of: HashMap::new(), next: 0, known: HashMap::new() } } }

impl<E: Clone + Eq + Hash> Ids<E> {
    pub fn id(&self, e: &E) -> Option<&String> { self.of.get(e) }
    /// The element that goes by this id now: "e5", or "e5c2" for a cell.
    pub fn on(id: &str, screen: &Screen<E>) -> Option<E> {
        let (row, cell) = id.split_once('c').map_or((id, None), |(r, c)| (r, c.parse::<usize>().ok()));
        let e = screen.entries.iter().find(|x| x.id == row)?;
        match cell { Some(c) => e.cells.get(c.wrapping_sub(1)).cloned(), None => if let Some(Target::El(x)) = &e.target { Some(x.clone()) } else { None } }
    }
    pub fn assign(&mut self, screen: &mut Screen<E>, before: Option<&Screen<E>>) {
        let mut claimed = HashSet::new();
        let mut pending = vec![];
        for (i, e) in screen.entries.iter_mut().enumerate().filter(|(_, e)| !e.is_note()) {
            let Some(Target::El(el)) = &e.target else { continue };
            match self.of.get(el) { Some(id) if claimed.insert(id.clone()) => e.id = id.clone(), _ => pending.push(i) }
        }
        let mut by_text: HashMap<&str, Vec<&str>> = HashMap::new();
        for e in before.iter().flat_map(|b| b.entries.iter()).filter(|e| !e.is_note() && !claimed.contains(&e.id)).rev() { by_text.entry(&e.text).or_default().push(&e.id); }
        // Lines that read the same ("Delete", three times) can only be told apart by their order, and that says nothing once
        // there are more or fewer of them.
        let mut counts: HashMap<String, usize> = HashMap::new();
        for i in &pending { *counts.entry(screen.entries[*i].text.clone()).or_default() += 1; }
        by_text.retain(|t, ids| { let n = counts.get(*t).copied().unwrap_or(0); ids.len() == n || (ids.len() <= 1 && n <= 1) });
        let mut found: HashMap<usize, String> = HashMap::new();
        for i in &pending { if let Some(id) = by_text.get_mut(screen.entries[*i].text.as_str()).and_then(|v| v.pop()) { found.insert(*i, id.to_string()); } }
        // Made anew with something else in it: the only one of its kind and name, before as now.
        let name = |e: &Entry<E>| if e.is_note() || e.label.is_empty() { None } else { Some((e.role, if e.role == "Row" { e.label.split(" | ").next().unwrap_or("").to_string() } else { e.label.clone() })) };
        let tally = |s: &Screen<E>| { let mut n: HashMap<(&str, String), usize> = HashMap::new(); for k in s.entries.iter().filter_map(name) { *n.entry(k).or_default() += 1; } n };
        if let Some(b) = before.filter(|_| found.len() < pending.len()) {
            let (were, are) = (tally(b), tally(screen));
            let taken: HashSet<String> = found.values().cloned().collect();
            for i in &pending {
                let Some(k) = name(&screen.entries[*i]).filter(|k| !found.contains_key(i) && were.get(k) == Some(&1) && are.get(k) == Some(&1)) else { continue };
                if let Some(old) = b.entries.iter().find(|e| name(e).as_ref() == Some(&k)).filter(|e| !claimed.contains(&e.id) && !taken.contains(&e.id)) { found.insert(*i, old.id.clone()); }
            }
        }
        if self.known.len() > 20000 { self.of.clear(); self.known.clear(); }
        for i in pending {
            let e = &mut screen.entries[i];
            e.id = match found.remove(&i) { Some(id) => id, None => { self.next += 1; format!("e{}", self.next) } };
            if let Some(Target::El(el)) = &e.target { self.of.insert(el.clone(), e.id.clone()); }
        }
        for e in &screen.entries { for (i, c) in e.cells.iter().enumerate() { if !self.of.contains_key(c) { self.of.insert(c.clone(), format!("{}c{}", e.id, i + 1)); } } }
        for e in screen.entries.iter().filter(|e| !e.is_note()) { self.known.insert(e.id.clone(), e.clone()); }
    }
}

/// What changed: ~ same element, new content; + new; - gone. Empty when nothing did.
pub fn diff<E>(before: &Screen<E>, after: &Screen<E>) -> String {
    let old: HashMap<&str, &str> = before.entries.iter().filter(|e| !e.is_note()).map(|e| (e.id.as_str(), e.text.as_str())).collect();
    let now: HashSet<&str> = after.entries.iter().map(|e| e.id.as_str()).collect();
    let notes: HashSet<&str> = before.entries.iter().filter(|e| e.is_note()).map(|e| e.text.as_str()).collect();
    let mut gone: Vec<String> = vec![];
    // When another window took over, everything before it is gone from view: saying so line by line is noise.
    if before.windows == after.windows { gone = before.entries.iter().filter(|e| !e.is_note() && !now.contains(e.id.as_str())).map(|e| format!("- {}", e.line())).collect(); }
    let mut out: Vec<String> = vec![];
    for e in &after.entries {
        if e.is_note() { if !notes.contains(e.text.as_str()) && !e.text.starts_with("# rows") { out.push(e.text.clone()); } continue; }
        match old.get(e.id.as_str()) { Some(t) if *t == e.text => {} Some(_) => out.push(format!("~ {}", e.line())), None => out.push(format!("+ {}", e.line())) }
    }
    // As many things in each list as before, and others of them in view: it scrolled, and what is out of view is still there.
    let totals = |s: &Screen<E>| s.entries.iter().filter(|e| e.is_note() && e.text.starts_with("# rows ")).filter_map(|e| e.text.split(" of ").nth(1)?.split(' ').next()?.parse::<usize>().ok()).collect::<Vec<_>>();
    let is_row = |l: &String| l.contains(" Row") || l.contains("[r");
    if gone.iter().any(is_row) && out.iter().any(|l| l.starts_with("+ ") && is_row(l)) && !totals(before).is_empty() && totals(before) == totals(after) {
        gone.retain(|l| !is_row(l));
        out.push("# this list has as many items as before: rows with + came into view".into());
    }
    if out.len() > 80 {
        let mut t = format!("(large change: new state)\n{}", after.entries.iter().take(120).map(|e| e.line()).collect::<Vec<_>>().join("\n"));
        if after.entries.len() > 120 { t += &format!("\n(+{} more lines: state with find to narrow)", after.entries.len() - 120); }
        return t;
    }
    if gone.len() > 8 { let n = gone.len() - 4; gone.truncate(4); gone.push(format!("- (and {n} more gone)")); }
    gone.extend(out);
    gone.join("\n")
}

pub enum Match<'a, E> { None, One(&'a Entry<E>), Many(Vec<&'a Entry<E>>) }

/// Symbols on keys and buttons, and the names accessibility gives them. Windows also spells out the digits.
const SAME_NAME: &[&[&str]] = &[
    &["×", "✕", "*", "x", "multiply", "multiply by", "times"], &["÷", "/", "divide", "divide by"],
    &["−", "–", "-", "subtract", "minus"], &["+", "add", "plus"], &["=", "equals", "equal"],
    &["%", "per cent", "percent", "percentage"], &["±", "+/-", "+/−", "⁺⁄₋", "change sign", "plus minus", "positive negative", "negate"],
    &["(", "open bracket", "open parenthesis", "left parenthesis"], &[")", "close bracket", "close parenthesis", "right parenthesis"],
    &[".", "decimal", "point", "decimal point", "decimal separator"], &["√", "square root"], &["c", "ac", "clear", "all clear"],
    &["×", "✕", "x", "close"], &["…", "⋯", "•••", "more", "more options"], &["←", "‹", "back"], &["→", "›", "forward"],
    &["0", "zero"], &["1", "one"], &["2", "two"], &["3", "three"], &["4", "four"], &["5", "five"], &["6", "six"], &["7", "seven"], &["8", "eight"], &["9", "nine"],
];

/// A cell by its row and column, "Water, February", if there is only one.
pub fn cell<E: Clone>(name: &str, entries: &[Entry<E>]) -> Option<E> {
    let q = name.to_lowercase();
    let mut hits = entries.iter().flat_map(|e| e.places.iter().zip(&e.cells)).filter(|(p, _)| p.to_lowercase() == q);
    let hit = hits.next()?.1.clone();
    if hits.next().is_some() { None } else { Some(hit) }
}

/// Exact label first (controls before plain text), then a unique partial match, if `part` of a name will do. Two different
/// partial matches are left to the agent: pressing the wrong button is worse than asking.
pub fn find<'a, E>(name: &str, entries: &'a [Entry<E>], need: Need, part: bool) -> Match<'a, E> {
    let q = name.to_lowercase();
    let trim = |s: &str| s.to_lowercase().trim_end_matches([':', '…', ' ']).trim_end_matches("...").to_string();
    let named: Vec<&Entry<E>> = entries.iter().filter(|e| !e.is_note() && e.fits(need)).collect();
    let best = |list: Vec<&'a Entry<E>>| -> Vec<&'a Entry<E>> {
        let controls: Vec<_> = list.iter().copied().filter(|e| e.is_control() && e.role != "Row" && e.role != "Heading").collect();
        let usable: Vec<_> = controls.iter().copied().filter(|e| e.enabled).collect();
        if !usable.is_empty() { return usable; }
        if !controls.is_empty() { return controls; }
        // Of a row and a mere text, such as the caption that says which row is chosen, the row is meant.
        let rows: Vec<_> = list.iter().copied().filter(|e| e.role != "Text").collect();
        if rows.is_empty() { list } else { rows }
    };
    let mut exact = best(named.iter().copied().filter(|e| e.label.to_lowercase() == q || e.text.to_lowercase() == q || (!e.label.is_empty() && trim(&e.label) == trim(name))).collect());
    // A row is called what its first column says: "Bin" beside a list and "bin | Today | Folder" in it are two of one name.
    fn first<E>(e: &Entry<E>) -> &str { if e.role == "Row" { e.label.split(" | ").next().unwrap_or("") } else { &e.label } }
    if exact.iter().any(|e| e.role == "Row") { let more: Vec<_> = named.iter().copied().filter(|r| r.role == "Row" && first(r).to_lowercase() == q && !exact.iter().any(|e| e.id == r.id)).collect(); exact.extend(more); }
    // Written exactly like one of them is reason enough to take that one.
    if exact.len() > 1 { let written: Vec<_> = exact.iter().copied().filter(|e| first(e) == name).collect(); if written.len() == 1 { exact = written; } }
    match exact.len() { 0 => {} 1 => return Match::One(exact[0]), _ => return Match::Many(exact) }
    // A key drawn as "×" is often called "Multiply by", and the other way round.
    for names in SAME_NAME.iter().filter(|names| names.contains(&q.as_str())) {
        let renamed = best(named.iter().copied().filter(|e| e.is_control() && names.contains(&e.label.to_lowercase().as_str())).collect());
        if renamed.len() == 1 { return Match::One(renamed[0]); }
    }
    // A row is known by any of its columns.
    let rows: Vec<_> = named.iter().copied().filter(|e| e.role == "Row" && e.label.to_lowercase().split(" | ").any(|c| c == q)).collect();
    if rows.len() == 1 { return Match::One(rows[0]); }
    if !part { return Match::None; }
    // Whole words before pieces of words, and a short name never as a piece: "No" is not in "Notice".
    let mut partial = best(named.iter().copied().filter(|e| has_words(&e.label.to_lowercase(), &q)).collect());
    if partial.is_empty() && q.chars().count() > 3 { partial = best(named.into_iter().filter(|e| e.label.to_lowercase().contains(&q)).collect()); }
    match partial.len() { 0 => rows.first().map_or(Match::None, |r| Match::One(r)), 1 => Match::One(partial[0]), _ => Match::Many(partial) }
}

/// `q` stands in `text` on its own, not as a piece of a longer word. Scripts written without spaces have no such edges.
pub fn has_words(text: &str, q: &str) -> bool {
    let joins = |a: Option<char>, b: Option<char>| matches!((a, b), (Some(a), Some(b)) if a.is_alphanumeric() && b.is_alphanumeric() && a < '\u{2e80}' && b < '\u{2e80}');
    !q.is_empty() && text.match_indices(q).any(|(i, _)| !joins(text[..i].chars().next_back(), q.chars().next()) && !joins(q.chars().next_back(), text[i + q.len()..].chars().next()))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn node(el: u32, role: &'static str, label: &str, value: &str) -> Node<u32> { let mut n = Node::new(el, role); n.label = label.into(); n.value = value.into(); n }
    fn screen(ids: &mut Ids<u32>, before: Option<&Screen<u32>>, nodes: Vec<Node<u32>>) -> Screen<u32> {
        let mut p = Printer::new(); for n in &nodes { p.show(n); }
        ids.assign(&mut p.screen, before); p.screen
    }
    fn lines(s: &Screen<u32>) -> Vec<String> { s.entries.iter().map(|e| e.line()).collect() }

    #[test]
    fn a_caption_becomes_the_name_of_the_control_after_it() {
        let s = screen(&mut Ids::default(), None, vec![node(1, "Text", "Size:", ""), node(2, "PopUpButton", "", "Small"), node(3, "Text", "Idle", "")]);
        assert_eq!(lines(&s), ["e1 PopUpButton \"Size\" = \"Small\"", "e2 Text \"Idle\""]);
    }

    #[test]
    fn a_long_text_says_what_its_line_leaves_out() {
        let s = screen(&mut Ids::default(), None, vec![node(1, "TextArea", "Notes", &format!("{}\nThe End", "x ".repeat(400)))]);
        assert!(!s.entries[0].text.contains("End") && s.entries[0].says("the end") && s.entries[0].says("x ⏎the end") && s.entries[0].says("x \nthe end") && !s.entries[0].says("the end x"));
    }

    #[test]
    fn a_key_answers_to_its_symbol_and_its_name() {
        let s = screen(&mut Ids::default(), None, vec![node(1, "Button", "Multiply by", ""), node(2, "Button", "Four", ""), node(3, "Button", "Close", ""), node(4, "Button", "=", "")]);
        let id = |q: &str| match find(q, &s.entries, Need::Any, true) { Match::One(e) => e.id.clone(), _ => String::new() };
        assert_eq!([id("×"), id("4"), id("Equals"), id("close"), id("Divide")], ["e1", "e2", "e4", "e3", ""]);
    }

    #[test]
    fn ids_follow_the_element_and_survive_a_rebuild() {
        let mut ids = Ids::default();
        let a = screen(&mut ids, None, vec![node(1, "TextField", "Name", ""), node(2, "Button", "Go", "")]);
        let b = screen(&mut ids, Some(&a), vec![node(1, "TextField", "Name", "Ada"), node(9, "Button", "Go", "")]);
        assert_eq!(lines(&b), ["e1 TextField \"Name\" = \"Ada\"", "e2 Button \"Go\""]);
        assert_eq!(diff(&a, &b), "~ e1 TextField \"Name\" = \"Ada\"");
        assert_eq!(diff(&b, &b), "");
    }

    #[test]
    fn one_of_several_that_look_alike_is_not_taken_for_another() {
        let mut ids = Ids::default();
        let buttons = |els: &[u32]| els.iter().map(|e| node(*e, "Button", "Delete", "")).collect::<Vec<_>>();
        let a = screen(&mut ids, None, buttons(&[1, 2, 3]));
        let b = screen(&mut ids, Some(&a), buttons(&[11, 12, 13]));
        assert_eq!(lines(&a), lines(&b)); // rebuilt as they were
        let c = screen(&mut ids, Some(&b), buttons(&[21, 22])); // one is gone, and nothing says which
        assert!(c.entries.iter().all(|e| b.entries.iter().all(|o| o.id != e.id)));
    }

    #[test]
    fn rows_print_on_one_line_and_match_by_column() {
        let mut row = node(5, "Row", "", ""); row.row = 3; row.children = vec![node(6, "Cell", "", ""), node(7, "Cell", "", "")];
        row.children[0].children = vec![node(8, "Text", "Item 3", "")]; row.children[1].children = vec![node(9, "Text", "14", ""), node(10, "Button", "Delete", "")];
        let mut t = node(4, "Table", "", ""); t.total_rows = 90; t.children = vec![row];
        let s = screen(&mut Ids::default(), None, vec![t]);
        assert_eq!(lines(&s), ["# rows 3-3 of 90 (state with find searches all)", "e1 Row[r3] \"Item 3 | 14\"", "e2 Button[r3,c2] \"Delete\""]);
        assert!(matches!(find("item 3", &s.entries, Need::Any, true), Match::One(e) if e.id == "e1"));
    }

    #[test]
    fn matching_prefers_controls_and_never_guesses_between_different_names() {
        let s = screen(&mut Ids::default(), None, vec![node(1, "Text", "Save", ""), node(2, "Button", "Save", ""), node(3, "Button", "Open file", ""), node(4, "Button", "Open folder", ""), node(5, "Button", "Export…", "")]);
        assert!(matches!(find("save", &s.entries, Need::Any, true), Match::One(e) if e.role == "Button"));
        assert!(matches!(find("open", &s.entries, Need::Any, true), Match::Many(v) if v.len() == 2));
        assert!(matches!(find("Export", &s.entries, Need::Any, true), Match::One(_)));
        assert!(matches!(find("nothing", &s.entries, Need::Any, true), Match::None));
        let row = |el: u32, first: &str, rest: &[&str]| { let mut r = node(el, "Row", "", ""); r.children = std::iter::once(first).chain(rest.iter().copied()).enumerate().map(|(i, t)| { let mut c = node(el * 10 + i as u32, "Cell", "", ""); c.children = vec![node(el * 100 + i as u32, "Text", t, "")]; c }).collect(); r };
        let s = screen(&mut Ids::default(), None, vec![row(1, "Bin", &[]), row(2, "bin", &["Today", "Folder"]), row(3, "src", &["Today", "Folder"])]);
        assert!(matches!(find("bin", &s.entries, Need::Any, true), Match::One(e) if e.id == "e2"));
        assert!(matches!(find("Bin", &s.entries, Need::Any, true), Match::One(e) if e.id == "e1"));
        assert!(matches!(find("BIN", &s.entries, Need::Any, true), Match::Many(v) if v.len() == 2));
    }

    #[test]
    fn a_step_finds_what_it_can_use_and_no_piece_of_another_word() {
        let s = screen(&mut Ids::default(), None, vec![node(1, "Tab", "Privacy Notice", ""), node(2, "Button", "Add Tulip", ""), node(3, "CheckBox", "Fern", ""), node(4, "TextField", "Fern", ""), node(5, "Button", "日本語を追加", "")]);
        let id = |q: &str, need, part| match find(q, &s.entries, need, part) { Match::One(e) => e.id.clone(), Match::Many(_) => "many".into(), Match::None => String::new() };
        assert_eq!([id("No", Need::Any, true), id("Noti", Need::Any, true), id("Tulip", Need::Any, true), id("Tulip", Need::Any, false), id("Tulip", Need::Value, true), id("日本", Need::Any, true)], ["", "e1", "e2", "", "", "e5"]);
        assert_eq!([id("Fern", Need::Any, true), id("Fern", Need::Value, true), id("Fern", Need::Switch, true)], ["many", "e4", "e3"]);
    }

    #[test]
    fn a_box_made_anew_with_other_text_is_still_that_box() {
        let mut ids = Ids::default();
        let a = screen(&mut ids, None, vec![node(1, "TextField", "Name", ""), node(2, "Button", "Go", ""), node(3, "Button", "Go", "")]);
        let b = screen(&mut ids, Some(&a), vec![node(11, "TextField", "Name", "Ada"), node(12, "Button", "Go", "")]);
        assert_eq!(b.entries[0].id, "e1");
        assert_eq!(b.entries[1].id, "e4");
        assert_eq!(ids.id(&1), ids.id(&11));
    }

    #[test]
    fn a_list_that_scrolled_lost_nothing() {
        let list = |first: usize, total: usize| {
            let mut s: Screen<u32> = Screen::default();
            s.entries.push(Entry::note(format!("# rows {first}-{} of {total} (state with find searches all)", first + 1)));
            for i in first..first + 2 { let mut e = Entry::note(format!("Row[r{i}] \"Item {i}\"")); e.id = format!("e{i}"); e.role = "Row"; s.entries.push(e); }
            s
        };
        let scrolled = diff(&list(1, 90), &list(5, 90));
        assert!(!scrolled.contains("- ") && scrolled.contains("+ e5 Row[r5]") && scrolled.contains("came into view"), "{scrolled}");
        assert!(diff(&list(1, 90), &list(2, 89)).contains("- e1 Row[r1]"));
    }

    #[test]
    fn a_table_of_boxes_on_a_page() {
        let cell = |id: u32, kids: Vec<Node<u32>>| { let mut c = node(id, "Cell", "", ""); c.children = kids; c };
        let row = |id: u32, n: usize, kids: Vec<Node<u32>>| { let mut r = node(id, "Row", "", ""); r.row = n; r.children = kids; r };
        let text = |id: u32, s: &str| node(id, "Text", s, "");
        let mut table = node(1, "Table", "", ""); table.total_rows = 3;
        table.children = vec![
            row(2, 1, vec![cell(3, vec![]), cell(4, vec![text(5, "January")]), cell(6, vec![text(7, "February")])]),
            row(8, 2, vec![cell(9, vec![text(10, "Water")]), cell(11, vec![node(12, "TextField", "", "24")]), cell(13, vec![node(14, "TextField", "", "27")])]),
            row(15, 3, vec![cell(16, vec![text(17, "Gas")]), cell(18, vec![text(19, "7")]), cell(20, vec![text(21, "7")])])];
        let mut page = node(0, "WebArea", "", ""); page.children = vec![table];
        let mut ids = Ids::default();
        assert_eq!(lines(&screen(&mut ids, None, vec![page])), ["e1 Row[r1] \" | January | February\"", "e2 Row[r2] \"Water\"", "e3 TextField[r2,c2] \"Water, January\" = \"24\"", "e4 TextField[r2,c3] \"Water, February\" = \"27\"", "e5 Row[r3] \"Gas | 7 | 7\""]);
    }
}
