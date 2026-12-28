/* The native part of tests/fuzz.py: draws the controls of GET /spec with WPF or WinForms, in the mood it is told, and posts what
   its own events said to /log, as tests/fuzz/page.html does. Never comes to the front by itself.
     csc /target:winexe ... win_fuzz_app.cs        (see build in winfuzz.py)        win_fuzz_app.exe wpf|winforms PORT */
using System; using System.Collections; using System.Collections.Generic; using System.Globalization; using System.Linq; using System.Net; using System.Text; using System.Threading;
using System.Web.Script.Serialization;
using W = System.Windows; using C = System.Windows.Controls; using P = System.Windows.Controls.Primitives; using A = System.Windows.Automation.AutomationProperties; using F = System.Windows.Forms; using D = System.Drawing;

class Control { public int id, style; public string kind, name, on; public double min, max, step; public string[] options, rows, cols; public bool gap; public int after; }

/* What does not depend on the toolkit: the spec, the mood, what the app knows, and telling it. */
abstract class Host {
    public int seed = -1; public string mood = ""; public List<Control> controls = new List<Control>(); public Dictionary<int, object> state = new Dictionary<int, object>(); public HashSet<int> open = new HashSet<int>();
    static readonly Random dice = new Random(); static readonly JavaScriptSerializer json = new JavaScriptSerializer(); readonly Queue<string> post = new Queue<string>(); int n; protected bool drawing; readonly string at;
    public static void Log(string s) { try { System.IO.File.AppendAllText(Environment.GetEnvironmentVariable("CU_USER_LOG") + ".app", (uint)Environment.TickCount + " " + s + "\n"); } catch (System.IO.IOException) { } } /* TEMP */
    protected Host(string port) { at = "http://127.0.0.1:" + port; }
    protected abstract void Draw(); protected abstract void Later(int ms, Action go); protected abstract void Banner(string text); public abstract void Run();
    protected void Start() {
        var t = new Thread(() => { var w = new WebClient { Encoding = Encoding.UTF8, Proxy = null }; while (true) { try { string next = null; lock (post) if (post.Count > 0) next = post.Peek(); if (next != null) { w.UploadString(at + "/log", next); lock (post) post.Dequeue(); } else { var s = w.DownloadString(at + "/spec"); Later(0, () => Take(s)); Thread.Sleep(60); } } catch (WebException) { Thread.Sleep(100); } } }) { IsBackground = true };
        t.Start(); alive = Environment.TickCount; Tick();
        /* An app that hangs says where, and ends: nobody could tell otherwise what it was doing. */
        var ui = Thread.CurrentThread; new Thread(() => { while (true) { Thread.Sleep(500); if (Environment.TickCount - alive < 15000) continue;
#pragma warning disable 618
            string where = ""; for (int i = 0; i < 3; i++) { try { ui.Suspend(); try { where += "\n-- " + new System.Diagnostics.StackTrace(ui, false); } finally { ui.Resume(); } } catch (Exception x) { where += "\n-- " + x.Message; } Thread.Sleep(300); }
#pragma warning restore 618
            System.IO.File.WriteAllText(Environment.GetEnvironmentVariable("CU_USER_LOG") + ".crash", "15 s without an answer, page " + seed + where); System.Diagnostics.Process.GetCurrentProcess().Kill(); } }) { IsBackground = true, Priority = ThreadPriority.Highest }.Start();
    }
    volatile int alive;
    void Tick() {
        Later(420, () => {
            alive = Environment.TickCount;
            if (mood == "stall" && dice.NextDouble() < .35) Thread.Sleep(150 + dice.Next(500));
            if (mood == "shift") Banner(dice.NextDouble() < .5 ? "News of the hour: number " + dice.Next(99) : null);
            Tick();
        });
    }
    void Take(string text) {
        var s = (Dictionary<string, object>)json.DeserializeObject(text); if ((int)s["seed"] == seed) return;
        seed = (int)s["seed"]; mood = (string)s["mood"]; controls.Clear(); state.Clear(); open.Clear(); Banner(null);
        foreach (Dictionary<string, object> c in (IEnumerable)s["controls"]) {
            Func<string, object> get = k => c.ContainsKey(k) ? c[k] : null; Func<string, string[]> list = k => get(k) == null ? null : ((IEnumerable)c[k]).Cast<object>().Select(o => o.ToString()).ToArray(); Func<string, double> num = k => get(k) == null ? 0 : Convert.ToDouble(get(k));
            var x = new Control { id = (int)c["id"], style = (int)c["style"], kind = (string)c["kind"], name = (string)c["name"], on = (string)c["on"], gap = (bool)c["gap"], after = (int)c["after"], min = num("min"), max = num("max"), step = num("step"), options = list("options"), rows = list("rows"), cols = list("cols") };
            controls.Add(x); state[x.id] = c["value"];
        }
        Redraw(); Send();
    }
    int drawn;
    protected void Redraw() { drawn++; drawing = true; Log("draw begin"); try { Draw(); } finally { drawing = false; Log("draw end"); } }
    void Send() { var s = json.Serialize(new Dictionary<string, object> { { "n", ++n }, { "seed", seed }, { "state", state.ToDictionary(k => k.Key.ToString(), k => k.Value) }, { "open", open.ToDictionary(k => k.ToString(), k => true) } }); lock (post) post.Enqueue(s); }
    /* The app hears of it now, or in a while; `all`: this kind of control is drawn anew by a page that does so. If everything was drawn
       meanwhile, from what the app knew then, it is drawn once more: an app that goes on showing what it no longer holds is wrong by itself. */
    protected void Commit(Control c, Func<object, object> v, bool all = true, bool part = false) {
        Log("commit " + c.name + " drawing=" + drawing + " known=" + controls.Contains(c) + " value=" + (c.kind == "cells" ? "" : Convert.ToString(v(state[c.id]))));
        if (drawing || !controls.Contains(c)) return; /* a box of the page before may be left only now */ int page = seed, was = drawn;
        Action go = () => { if (page != seed) return; state[c.id] = v(state[c.id]); Send(); if (all && mood == "redraw") Later(0, () => { if (page == seed) Redraw(); }); else if (part || drawn != was) Later(0, () => { if (page == seed) Redraw(); }); };
        if (mood == "slow") InOrder(c.id, go); else go();
    }
    /* Slow, but in order: an app that lets an old answer overtake a new one is wrong by itself. */
    readonly Dictionary<int, Queue<Action>> waiting = new Dictionary<int, Queue<Action>>();
    void InOrder(int id, Action go) { if (!waiting.ContainsKey(id)) waiting[id] = new Queue<Action>(); waiting[id].Enqueue(go); Later(120 + dice.Next(500), () => waiting[id].Dequeue()()); }
    protected void Open(Control c, int ms, bool yes = true) { int page = seed; Later(ms, () => { if (page == seed) { if (yes) open.Add(c.id); else open.Remove(c.id); Redraw(); Send(); } }); }
    protected static string Plain(string s) { return (s ?? "").Replace("\r\n", "\n").Replace("\r", "\n"); }
    protected static string Number(double d) { return d.ToString(CultureInfo.InvariantCulture); }
    protected string Text(Control c) { return Convert.ToString(state[c.id], CultureInfo.InvariantCulture); }
    protected static string Amp(string s) { return s.Replace("&", "&&"); }
}

class Wpf : Host {
    readonly W.Window w = new W.Window { Title = "Fuzz", Width = 640, Height = 700, Left = 60, Top = 40, ShowActivated = false }; readonly C.StackPanel form = new C.StackPanel { Margin = new W.Thickness(12) }; readonly C.TextBlock banner = new C.TextBlock(); readonly W.Threading.Dispatcher ui = W.Threading.Dispatcher.CurrentDispatcher;
    public Wpf(string port) : base(port) { }
    public override void Run() { var all = new C.StackPanel(); all.Children.Add(banner); all.Children.Add(form); w.Content = new C.ScrollViewer { Content = all }; w.Loaded += (s, e) => Start(); w.ShowDialog(); }
    protected override void Later(int ms, Action go) { if (ms == 0) { ui.BeginInvoke(go); return; } var t = new W.Threading.DispatcherTimer { Interval = TimeSpan.FromMilliseconds(ms) }; t.Tick += (s, e) => { t.Stop(); go(); }; t.Start(); }
    protected override void Banner(string text) { banner.Text = text ?? ""; banner.Padding = new W.Thickness(text == null ? 0 : 14); banner.Height = text == null ? 0 : 50; }
    static T Named<T>(T e, string name) where T : W.UIElement { A.SetName(e, name); return e; }
    /* The ways a WPF window says what a box is called. */
    W.UIElement Label(Control c, C.Control box) {
        var p = new C.StackPanel { Orientation = C.Orientation.Horizontal, Margin = new W.Thickness(0, 3, 0, 3) }; box.MinWidth = 220;
        if (c.style == 3) { A.SetName(box, c.name); p.Children.Add(box); return p; }
        var l = c.style == 1 ? (W.UIElement)new C.TextBlock { Text = c.name + ": " } : new C.Label { Content = c.name, Target = c.style == 0 ? box : null };
        if (c.style == 2) A.SetLabeledBy(box, l); p.Children.Add(l); p.Children.Add(box); return p;
    }
    C.TextBox Box(Control c, bool lines) {
        var t = new C.TextBox { Text = Text(c), AcceptsReturn = lines }; if (lines) t.Height = 50;
        if (c.on == "input" || c.kind == "late") t.TextChanged += (s, e) => { var v = Plain(t.Text); Commit(c, x => v, false); }; else { var had = Plain(t.Text); t.LostFocus += (s, e) => { var v = Plain(t.Text); if (v != had) { had = v; Commit(c, x => v); } }; }
        return t;
    }
    protected override void Draw() {
        if (seed < 0) return;
        form.Children.Clear(); form.Children.Add(new C.TextBlock { Text = "Page " + seed, FontSize = 22 });
        foreach (var c in controls) { var e = Make(c); if (c.gap) ((W.FrameworkElement)e).Margin = new W.Thickness(0, 0, 0, 480); form.Children.Add(e); }
    }
    W.UIElement Make(Control c) {
        switch (c.kind) {
        case "text": return Label(c, Box(c, false));
        case "area": return Label(c, Box(c, true));
        case "number": { var t = new C.TextBox { Text = Text(c) }; t.TextChanged += (s, e) => { var v = t.Text; Commit(c, x => v, false); }; return Label(c, t); }
        case "range": { var r = new C.Slider { Minimum = c.min, Maximum = c.max, SmallChange = c.step, LargeChange = c.step, TickFrequency = c.step, IsSnapToTickEnabled = true, Value = double.Parse(Text(c), CultureInfo.InvariantCulture) }; r.ValueChanged += (s, e) => { var v = Number(e.NewValue); Commit(c, x => v); }; return Label(c, r); }
        case "date": { var d = new C.DatePicker { SelectedDate = DateTime.Parse(Text(c), CultureInfo.InvariantCulture) }; d.SelectedDateChanged += (s, e) => { var v = d.SelectedDate == null ? "" : d.SelectedDate.Value.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture); Commit(c, x => v, false); }; return Label(c, d); }
        case "select": { var s = new C.ComboBox { ItemsSource = c.options, SelectedItem = Text(c) }; s.SelectionChanged += (o, e) => { var v = (string)s.SelectedItem; Commit(c, x => v); }; return Label(c, s); }
        case "check": { var b = new C.CheckBox { Content = new C.TextBlock { Text = c.name }, IsChecked = (bool)state[c.id] }; A.SetName(b, c.name); b.Click += (s, e) => { var v = b.IsChecked == true; Commit(c, x => v); }; return b; }
        case "toggle": { var b = new P.ToggleButton { Content = new C.TextBlock { Text = c.name }, IsChecked = (bool)state[c.id], HorizontalAlignment = W.HorizontalAlignment.Left }; A.SetName(b, c.name); b.Click += (s, e) => { var v = b.IsChecked == true; Commit(c, x => v); }; return b; }
        case "radio": { var g = new C.StackPanel(); foreach (var o in c.options) { var v = o; var b = new C.RadioButton { Content = o, GroupName = "g" + c.id, IsChecked = o == Text(c) }; b.Checked += (s, e) => Commit(c, x => v); g.Children.Add(b); } return new C.GroupBox { Header = new C.TextBlock { Text = c.name }, Content = g }; }
        case "count": { var b = Press(c.name, () => Commit(c, x => (int)x + 1, true, true)); var p = new C.StackPanel { Orientation = C.Orientation.Horizontal }; p.Children.Add(b); p.Children.Add(new C.TextBlock { Text = " " + state[c.id] }); return p; }
        case "rich": { var t = Named(new C.RichTextBox { Height = 40 }, c.name); t.Document.Blocks.Clear(); t.Document.Blocks.Add(new W.Documents.Paragraph(new W.Documents.Run(Text(c)))); t.TextChanged += (s, e) => { var v = Plain(new W.Documents.TextRange(t.Document.ContentStart, t.Document.ContentEnd).Text).TrimEnd('\n'); Commit(c, x => v, false); }; return t; }
        case "list": { var l = Named(new C.ListBox { ItemsSource = c.options, SelectedItem = Text(c) }, c.name); l.SelectionChanged += (s, e) => { var v = (string)l.SelectedItem; Commit(c, x => v); }; return l; }
        case "tabs": { var t = Named(new C.TabControl(), c.name); foreach (var o in c.options) t.Items.Add(new C.TabItem { Header = o, Content = new C.TextBlock { Text = "About " + o }, IsSelected = o == Text(c) }); t.SelectionChanged += (s, e) => { if (t.SelectedItem == null) return; var v = (string)((C.TabItem)t.SelectedItem).Header; Commit(c, x => v); }; return t; }
        case "cells": {
            var g = new C.DataGrid { AutoGenerateColumns = false, CanUserAddRows = false, CanUserSortColumns = false }; var data = new System.Data.DataTable(); data.Columns.Add("Row"); foreach (var k in c.cols) data.Columns.Add(k); var now = (Dictionary<string, object>)state[c.id];
            foreach (var r in c.rows) data.Rows.Add(new object[] { r }.Concat(c.cols.Select(k => now[r + ", " + k])).ToArray());
            foreach (System.Data.DataColumn k in data.Columns) g.Columns.Add(new C.DataGridTextColumn { Header = k.ColumnName, Binding = new W.Data.Binding("[" + k.ColumnName + "]"), IsReadOnly = k.Ordinal == 0 }); g.ItemsSource = data.DefaultView;
            data.ColumnChanged += (s, e) => { var key = e.Row[0] + ", " + e.Column.ColumnName; var v = Convert.ToString(e.ProposedValue); Commit(c, x => new Dictionary<string, object>((Dictionary<string, object>)x) { { "", 0 } }.Where(q => q.Key != "" && q.Key != key).Concat(new[] { new KeyValuePair<string, object>(key, v) }).ToDictionary(q => q.Key, q => q.Value)); }; return g; }
        case "fold": { var f = new C.Expander { Header = new C.TextBlock { Text = c.name }, Content = new C.TextBlock { Text = "What is inside " + c.name }, IsExpanded = (bool)state[c.id] }; A.SetName(f, c.name); f.Expanded += (s, e) => Commit(c, x => true); f.Collapsed += (s, e) => Commit(c, x => false); return f; }
        case "late": { var p = new C.StackPanel(); p.Children.Add(Press("Add " + c.name, () => Open(c, c.after))); if (open.Contains(c.id)) p.Children.Add(Named(Box(c, false), c.name)); return p; }
        case "ask": { var p = new C.StackPanel(); p.Children.Add(Press("Remove " + c.name, () => Later(c.after, () => Ask(c)))); p.Children.Add(new C.TextBlock { Text = " " + state[c.id] }); return p; }
        case "menu": {
            var m = new C.Menu { HorizontalAlignment = W.HorizontalAlignment.Left }; W.Input.FocusManager.SetIsFocusScope(m, false); /* or a box left for the menu is never told so, by nobody's Tab */ var top = new C.MenuItem { Header = new C.TextBlock { Text = c.name } }; A.SetName(top, c.name); foreach (var o in c.options) { var v = o; var i = new C.MenuItem { Header = o }; i.Click += (s, e) => Commit(c, x => v, true, true); top.Items.Add(i); }
            m.Items.Add(top); var p = new C.StackPanel { Orientation = C.Orientation.Horizontal }; p.Children.Add(m); p.Children.Add(new C.TextBlock { Text = " now " + state[c.id] }); return p; }
        }
        return new C.TextBlock { Text = c.kind };
    }
    static C.Button Press(string name, Action go) { var b = new C.Button { Content = new C.TextBlock { Text = name }, HorizontalAlignment = W.HorizontalAlignment.Left }; A.SetName(b, name); b.Click += (s, e) => go(); return b; }
    void Ask(Control c) {
        var d = new W.Window { Owner = w, Title = "Remove " + c.name + "?", Width = 320, Height = 150, ShowActivated = false, WindowStartupLocation = W.WindowStartupLocation.CenterOwner }; var p = new C.StackPanel { Margin = new W.Thickness(12) }; p.Children.Add(new C.TextBlock { Text = "Really remove " + c.name + "?" });
        int add = 0; p.Children.Add(Press("Yes, remove it", () => { add = 1; d.Close(); })); p.Children.Add(Press("Keep it", () => d.Close())); d.Content = p; d.ShowDialog(); int more = add; Commit(c, x => (int)x + more, true, true);
    }
}

class Forms : Host {
    class Back : F.Form { protected override bool ShowWithoutActivation { get { return true; } } }
    readonly F.Form w = new Back { Text = "Fuzz", Width = 640, Height = 700, StartPosition = F.FormStartPosition.Manual, Location = new D.Point(60, 40), AutoScroll = true }; readonly F.FlowLayoutPanel form = new F.FlowLayoutPanel { FlowDirection = F.FlowDirection.TopDown, WrapContents = false, AutoSize = true, Top = 0 }; readonly F.Label banner = new F.Label { Height = 0, Width = 500, Dock = F.DockStyle.Top };
    public Forms(string port) : base(port) { }
    public override void Run() { F.Application.EnableVisualStyles(); w.Controls.Add(form); w.Controls.Add(banner); w.Shown += (s, e) => Start(); F.Application.Run(w); }
    protected override void Later(int ms, Action go) { if (ms == 0) { w.BeginInvoke(go); return; } var t = new F.Timer { Interval = ms }; t.Tick += (s, e) => { t.Dispose(); go(); }; t.Start(); }
    protected override void Banner(string text) { banner.Text = text ?? ""; banner.Height = text == null ? 0 : 44; form.Top = banner.Height + w.AutoScrollPosition.Y; }
    F.Control Row(params F.Control[] all) { var p = new F.FlowLayoutPanel { AutoSize = true, WrapContents = false }; p.Controls.AddRange(all); return p; }
    F.Control Label(Control c, F.Control box) { box.Width = 220; if (c.style == 3) { box.AccessibleName = c.name; return Row(box); } return Row(new F.Label { Text = c.style == 1 ? c.name + ":" : c.name, UseMnemonic = false, AutoSize = true }, box); }
    F.TextBox Box(Control c, bool lines) {
        var t = new F.TextBox { Multiline = lines, Text = Text(c).Replace("\n", "\r\n") }; if (lines) t.Height = 50;
        if (c.on == "input" || c.kind == "late") t.TextChanged += (s, e) => { var v = Plain(t.Text); Commit(c, x => v, false); }; else { var had = Plain(t.Text); t.Validated += (s, e) => { var v = Plain(t.Text); if (v != had) { had = v; Commit(c, x => v); } }; }
        return t;
    }
    protected override void Draw() {
        if (seed < 0) return; var at = w.AutoScrollPosition; w.SuspendLayout(); form.SuspendLayout(); var old = form.Controls.Cast<F.Control>().ToArray(); form.Controls.Clear();
        form.Controls.Add(new F.Label { Text = "Page " + seed, AutoSize = true }); foreach (var c in controls) { var e = Make(c); if (c.gap) e.Margin = new F.Padding(3, 3, 3, 480); form.Controls.Add(e); }
        form.ResumeLayout(); w.ResumeLayout(); w.AutoScrollPosition = new D.Point(-at.X, -at.Y); foreach (var o in old) o.Dispose();
    }
    static F.Button Press(string name, Action go) { var b = new F.Button { Text = name, UseMnemonic = false, AutoSize = true }; b.Click += (s, e) => go(); return b; }
    F.Control Make(Control c) {
        switch (c.kind) {
        case "text": return Label(c, Box(c, false));
        case "area": return Label(c, Box(c, true));
        case "number": { var n = new F.NumericUpDown { Minimum = (decimal)c.min, Maximum = (decimal)c.max, Increment = (decimal)c.step, Value = decimal.Parse(Text(c), CultureInfo.InvariantCulture) }; n.Enter += (s, e) => Log("enter " + c.name + " " + n.Controls[1].Handle); n.Leave += (s, e) => Log("leave " + c.name + " " + n.Controls[1].Handle + " drawing=" + drawing); n.Controls[1].LostFocus += (s, e) => Log("lostfocus " + c.name + " " + s.GetHashCode() + " text=" + n.Controls[1].Text + " drawing=" + drawing); n.Controls[1].GotFocus += (s, e) => Log("gotfocus " + c.name + " " + n.Controls[1].Handle); n.Controls[1].TextChanged += (s, e) => Log("textchanged " + c.name + " " + n.Controls[1].Handle + " " + n.Controls[1].Text + " drawing=" + drawing); n.ValueChanged += (s, e) => { var v = n.Value.ToString("0", CultureInfo.InvariantCulture); Commit(c, x => v); }; return Label(c, n); }
        case "range": { var r = new F.TrackBar { Minimum = (int)c.min, Maximum = (int)c.max, SmallChange = (int)c.step, LargeChange = (int)c.step, TickFrequency = (int)c.step, Value = int.Parse(Text(c)) }; r.ValueChanged += (s, e) => { var v = r.Value.ToString(); Commit(c, x => v); }; return Label(c, r); }
        case "date": { var d = new F.DateTimePicker { Format = F.DateTimePickerFormat.Short, Value = DateTime.Parse(Text(c), CultureInfo.InvariantCulture) }; d.ValueChanged += (s, e) => { var v = d.Value.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture); Commit(c, x => v, false); }; return Label(c, d); }
        case "select": { var s = new F.ComboBox { DropDownStyle = F.ComboBoxStyle.DropDownList }; s.Items.AddRange(c.options); s.SelectedItem = Text(c); s.SelectedIndexChanged += (o, e) => { var v = (string)s.SelectedItem; Commit(c, x => v); }; return Label(c, s); }
        case "check": { var b = new F.CheckBox { Text = c.name, UseMnemonic = false, AutoSize = true, Checked = (bool)state[c.id] }; b.CheckedChanged += (s, e) => { var v = b.Checked; Commit(c, x => v); }; return b; }
        case "toggle": { var b = new F.CheckBox { Appearance = F.Appearance.Button, Text = c.name, UseMnemonic = false, AutoSize = true, Checked = (bool)state[c.id] }; b.CheckedChanged += (s, e) => { var v = b.Checked; Commit(c, x => v); }; return b; }
        case "radio": { var g = new F.GroupBox { Text = Amp(c.name), AutoSize = true }; var p = new F.FlowLayoutPanel { AutoSize = true, Dock = F.DockStyle.Fill }; foreach (var o in c.options) { var v = o; var b = new F.RadioButton { Text = o, AutoSize = true, Checked = o == Text(c) }; b.CheckedChanged += (s, e) => { if (b.Checked) Commit(c, x => v); }; p.Controls.Add(b); } g.Controls.Add(p); return g; }
        case "count": return Row(Press(c.name, () => Commit(c, x => (int)x + 1, true, true)), new F.Label { Text = " " + state[c.id], AutoSize = true });
        case "rich": { var t = new F.RichTextBox { Width = 300, Height = 40, Text = Text(c), AccessibleName = c.name }; t.TextChanged += (s, e) => { var v = Plain(t.Text); Commit(c, x => v, false); }; return t; }
        case "list": { var l = new F.ListBox { AccessibleName = c.name, Height = 70 }; l.Items.AddRange(c.options); l.SelectedItem = Text(c); l.SelectedIndexChanged += (s, e) => { var v = (string)l.SelectedItem; Commit(c, x => v); }; return l; }
        case "tabs": { var t = new F.TabControl { AccessibleName = c.name, Height = 60, Width = 400 }; foreach (var o in c.options) t.TabPages.Add(o); t.SelectedIndex = Array.IndexOf(c.options, Text(c)); t.SelectedIndexChanged += (s, e) => { var v = t.SelectedTab.Text; Commit(c, x => v); }; return t; }
        case "cells": {
            var g = new F.DataGridView { AllowUserToAddRows = false, RowHeadersVisible = false, Width = 460, Height = 120, AccessibleName = c.name }; g.Columns.Add("h", " "); g.Columns[0].ReadOnly = true; foreach (var k in c.cols) g.Columns.Add(k, k); foreach (F.DataGridViewColumn k in g.Columns) k.SortMode = F.DataGridViewColumnSortMode.NotSortable; var now = (Dictionary<string, object>)state[c.id];
            foreach (var r in c.rows) g.Rows.Add(new object[] { r }.Concat(c.cols.Select(k => now[r + ", " + k])).ToArray());
            g.CellValueChanged += (s, e) => { if (e.RowIndex < 0) return; var key = c.rows[e.RowIndex] + ", " + c.cols[e.ColumnIndex - 1]; var v = Convert.ToString(g[e.ColumnIndex, e.RowIndex].Value); Commit(c, x => ((Dictionary<string, object>)x).ToDictionary(q => q.Key, q => q.Key == key ? v : q.Value)); }; return g; }
        case "fold": { var t = new F.TreeView { AccessibleName = "Branches", Height = 50, Width = 300 }; var b = t.Nodes.Add(c.name); b.Nodes.Add("What is inside " + c.name); if ((bool)state[c.id]) b.Expand(); t.AfterExpand += (s, e) => Commit(c, x => true); t.AfterCollapse += (s, e) => Commit(c, x => false); return t; }
        case "late": { var add = Press("Add " + c.name, () => Open(c, c.after)); if (!open.Contains(c.id)) return Row(add); var t = Box(c, false); t.AccessibleName = c.name; return Row(add, t); }
        case "ask": return Row(Press("Remove " + c.name, () => Later(c.after, () => Ask(c))), new F.Label { Text = " " + state[c.id], AutoSize = true });
        case "menu": { var m = new F.MenuStrip { Dock = F.DockStyle.None }; var top = new F.ToolStripMenuItem(Amp(c.name)); foreach (var o in c.options) { var v = o; top.DropDownItems.Add(o, null, (s, e) => Commit(c, x => v, true, true)); } m.Items.Add(top); return Row(m, new F.Label { Text = " now " + state[c.id], AutoSize = true }); }
        }
        return new F.Label { Text = c.kind };
    }
    void Ask(Control c) {
        using (var d = new Back { Text = "Remove " + c.name + "?", Width = 340, Height = 160, StartPosition = F.FormStartPosition.CenterParent }) {
            var p = new F.FlowLayoutPanel { Dock = F.DockStyle.Fill, FlowDirection = F.FlowDirection.TopDown }; int add = 0; p.Controls.Add(new F.Label { Text = "Really remove " + c.name + "?", UseMnemonic = false, AutoSize = true }); p.Controls.Add(Press("Yes, remove it", () => { add = 1; d.Close(); })); p.Controls.Add(Press("Keep it", () => d.Close())); d.Controls.Add(p); d.ShowDialog(w); Commit(c, x => (int)x + add, true, true);
        }
    }
}

static class Program { [STAThread] static void Main(string[] a) { AppDomain.CurrentDomain.UnhandledException += (s, e) => System.IO.File.WriteAllText(Environment.GetEnvironmentVariable("CU_USER_LOG") + ".crash", e.ExceptionObject.ToString()); F.Application.SetUnhandledExceptionMode(F.UnhandledExceptionMode.ThrowException); ServicePointManager.DefaultConnectionLimit = 4; (a[0] == "wpf" ? (Host)new Wpf(a[1]) : new Forms(a[1])).Run(); } }
