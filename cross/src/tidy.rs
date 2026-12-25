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
        // GTK 4 calls one that is open by its title and by all that is in it.
        if n.role == "Button" && n.expanded == Some(true) { if let Some(title) = first_text(&n.children).filter(|t| n.label.strip_prefix(t.as_str()).is_some_and(|rest| rest.starts_with(' '))) { n.label = title; } }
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

#[cfg(test)]
mod tests {
    use super::*;

    fn node(role: &'static str, label: &str, children: Vec<Node<u32>>) -> Node<u32> { let mut n = Node::new(0, role); n.label = label.into(); n.children = children; n }

    #[test]
    fn what_a_control_holds_is_not_its_name() {
        // An open drop-down is not called like the first thing it offers.
        let mut list = node("PopUpButton", "", vec![node("Button", "10", vec![]), node("Group", "", vec![node("Row", "", vec![node("Text", "1", vec![])]), node("Row", "", vec![node("Text", "10", vec![])])])]);
        list.value = "10".into();
        tidy(&mut list);
        assert_eq!(list.label, "");
        // Something opened is called as it was while it was closed, and what is in it is still there.
        let mut open = node("Button", "Details It is blue", vec![node("Text", "Details", vec![]), node("Text", "It is blue", vec![])]);
        open.expanded = Some(true);
        tidy(&mut open);
        assert_eq!((open.label.as_str(), open.children.len()), ("Details", 1));
    }
}
