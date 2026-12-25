/* Probe only: windows with very much in them, and one that freezes when told. probe_app.exe wpf|wpfgrid|forms|tree|frozen ROWS */
using System; using System.Data; using System.Linq; using System.Threading; using W = System.Windows; using C = System.Windows.Controls; using F = System.Windows.Forms;
class Item { public string Name { get; set; } public string Size { get; set; } public string Kind { get; set; } }
static class Program {
    [STAThread] static void Main(string[] a) {
        int n = int.Parse(a[1]); var title = "Probe " + a[0];
        if (a[0].StartsWith("wpf")) {
            var items = Enumerable.Range(1, n).Select(i => new Item { Name = "File " + i, Size = i * 7 + " KB", Kind = "Text" }).ToList(); var box = new C.TextBox { Text = "old", Width = 200 }; W.Automation.AutomationProperties.SetName(box, "Title");
            var p = new C.DockPanel(); C.DockPanel.SetDock(box, C.Dock.Top); p.Children.Add(box); var b = new C.Button { Content = "Count" }; int k = 0; b.Click += (s, e) => box.Text = "count " + ++k; C.DockPanel.SetDock(b, C.Dock.Top); p.Children.Add(b);
            if (a[0] == "wpfgrid") p.Children.Add(new C.DataGrid { ItemsSource = items }); else if (a[0] == "wpfmany") { var w2 = new C.WrapPanel(); for (int i = 0; i < n; i++) w2.Children.Add(new C.Button { Content = "Key " + i, Width = 60 }); p.Children.Add(new C.ScrollViewer { Content = w2 }); } else p.Children.Add(new C.ListBox { ItemsSource = items, DisplayMemberPath = "Name" });
            new W.Window { Title = title, Width = 900, Height = 700, ShowActivated = false, Content = p }.ShowDialog();
        } else {
            var f = new Quiet { Text = title, Width = 900, Height = 700 }; var box = new F.TextBox { Text = "old", Dock = F.DockStyle.Top, AccessibleName = "Title" }; var b = new F.Button { Text = "Count", Dock = F.DockStyle.Top }; int k = 0; b.Click += (s, e) => box.Text = "count " + ++k;
            if (a[0] == "forms") { var l = new F.ListView { Dock = F.DockStyle.Fill, View = F.View.Details }; l.Columns.Add("Name", 300); l.Columns.Add("Size", 200); l.Columns.Add("Kind", 200); l.Items.AddRange(Enumerable.Range(1, n).Select(i => new F.ListViewItem(new[] { "File " + i, i * 7 + " KB", "Text" })).ToArray()); f.Controls.Add(l); }
            else if (a[0] == "tree") { var t = new F.TreeView { Dock = F.DockStyle.Fill }; t.Nodes.AddRange(Enumerable.Range(1, n).Select(i => new F.TreeNode("Branch " + i)).ToArray()); f.Controls.Add(t); }
            else if (a[0] == "frozen") { var z = new F.Button { Text = "Freeze", Dock = F.DockStyle.Top }; z.Click += (s, e) => Thread.Sleep(n); f.Controls.Add(z); }
            f.Controls.Add(b); f.Controls.Add(box); F.Application.Run(f);
        }
    }
    class Quiet : F.Form { protected override bool ShowWithoutActivation { get { return true; } } }
}
