//! Accessibility trees say many things twice. This takes the repeats out, the same way on every system.
use crate::platform::Node;

/// A first row that holds no cells names the columns (GTK 4).
pub fn head<E>(n: &mut Node<E>) {
    let Some(i) = n.children.iter().position(|c| c.role == "Row") else { return };
    if n.children.len() < 2 || n.children[i].children.is_empty() || n.children[i].children.iter().any(|c| c.role == "Cell") { return; }
    n.columns = n.children.remove(i).children.iter().map(|c| c.label.clone()).collect();
}

/// Rows of a web table may sit inside row groups.
pub fn number<E>(nodes: &mut [Node<E>], n: &mut usize) { for c in nodes { if c.role == "Row" { *n += 1; c.row = *n; } else { number(&mut c.children, n); } } }

/// Drop text that only repeats its parent's name: a button's own label, a link's own words.
pub fn tidy<E>(n: &mut Node<E>) {
    if matches!(n.role, "Button" | "Link" | "CheckBox" | "RadioButton" | "Switch" | "Tab" | "MenuItem" | "Heading" | "MenuButton" | "PopUpButton" | "Text") {
        // What a drop-down shows is its value, not its name.
        if n.label.is_empty() { n.label = first_text(&n.children).filter(|t| n.role != "PopUpButton" || *t != n.value).unwrap_or_default(); }
        let (label, value) = (n.label.clone(), n.value.clone());
        prune(&mut n.children, &label, &value);
    }
    // What is written in a box is its value, and not once more a text beside it.
    if crate::screen::is_text(n.role) { n.children.retain(|c| c.role != "Text"); }
    // Text wrapped in a paragraph is one text.
    if n.role == "Text" && n.children.iter().all(|c| c.role == "Text") && !n.label.is_empty() { n.children.clear(); }
}
/// What a list in it offers is not its name: an open drop-down would be called like its first option.
fn first_text<E>(nodes: &[Node<E>]) -> Option<String> { nodes.iter().filter(|c| c.role != "Row").find_map(|c| if !c.label.is_empty() && matches!(c.role, "Text" | "Image" | "Group") { Some(c.label.clone()) } else { first_text(&c.children) }) }
fn prune<E>(nodes: &mut Vec<Node<E>>, label: &str, value: &str) {
    nodes.retain(|c| !(matches!(c.role, "Text" | "Image") && (c.label.is_empty() || label.contains(c.label.trim()) || c.label == value)));
    for c in nodes { if matches!(c.role, "Group" | "Button") { prune(&mut c.children, label, value); if c.label == label && c.role == "Group" { c.label.clear(); } } }
}
