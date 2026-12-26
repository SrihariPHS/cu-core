# A small shop window in WPF, whose controls are drawn by the app and have no window of their own. It writes what it saw to $env:CU_WPF_LOG.
Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
[xml]$x = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml" Title="WPF shop" Width="520" Height="620" Left="40" Top="40" ShowActivated="False">
 <DockPanel>
  <Menu DockPanel.Dock="Top"><MenuItem Header="_File"><MenuItem x:Name="mark" Header="_Mark"/><MenuItem x:Name="ask" Header="_Ask..."/></MenuItem></Menu>
  <StackPanel Margin="12">
   <Label Target="{Binding ElementName=name}">Name</Label><TextBox x:Name="name" AutomationProperties.Name="Name"/>
   <Label>Notes</Label><TextBox x:Name="notes" AutomationProperties.Name="Notes" AcceptsReturn="True" Height="60"/>
   <Label>Secret</Label><PasswordBox x:Name="secret" AutomationProperties.Name="Secret"/>
   <CheckBox x:Name="gift">Gift wrap</CheckBox><RadioButton x:Name="slow" GroupName="s" IsChecked="True">Slow</RadioButton><RadioButton x:Name="fast" GroupName="s">Fast</RadioButton>
   <ComboBox x:Name="country" AutomationProperties.Name="Country" SelectedIndex="0"><ComboBoxItem>Australia</ComboBoxItem><ComboBoxItem>Brazil</ComboBoxItem><ComboBoxItem>Japan</ComboBoxItem></ComboBox>
   <Slider x:Name="qty" AutomationProperties.Name="Quantity" Maximum="10"/>
   <DatePicker x:Name="day" AutomationProperties.Name="Day"/>
   <ListBox x:Name="list" AutomationProperties.Name="Orders" Height="90"/>
   <Button x:Name="save" Margin="0,8,0,0">Save order</Button><Button x:Name="load">Load price</Button><TextBlock x:Name="price">No price</TextBlock>
   <TextBox x:Name="draft" AutomationProperties.Name="Draft" AcceptsReturn="True" Text="old draft" Height="50"/>
  </StackPanel></DockPanel>
</Window>
'@
$w = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $x)); $c = @{}
foreach ($n in 'mark','ask','name','notes','secret','gift','fast','country','qty','day','list','save','load','price','draft') { $c[$n] = $w.FindName($n) }
# A form can replace its editor while input is in flight. Preserve the value the app actually saw.
$c.draft.add_TextChanged({
  if ($this.IsKeyboardFocused -and $this.Text.EndsWith("`n")) {
    $parent = $this.Parent
    $next = New-Object Windows.Controls.TextBox
    $next.AcceptsReturn = $true; $next.Height = 50; $next.Text = $this.Text
    [Windows.Automation.AutomationProperties]::SetName($next, 'Draft')
    $parent.Children.Remove($this); [void]$parent.Children.Add($next); $c.draft = $next
  }
})
$s = @{ saved = 0; marked = 0; asked = ''; keys = 0; double = '' }
1..500 | ForEach-Object { [void]$c.list.Items.Add("Order $_") }
$write = {
  $o = @{ name = $c.name.Text; notes = $c.notes.Text; draft = $c.draft.Text; secret = $c.secret.Password; gift = [bool]$c.gift.IsChecked; fast = [bool]$c.fast.IsChecked; country = $c.country.Text; qty = $c.qty.Value; day = "$($c.day.SelectedDate)"; order = "$($c.list.SelectedItem)"; active = $w.IsActive } + $s
  [IO.File]::WriteAllText($env:CU_WPF_LOG, ($o | ConvertTo-Json -Compress))
}
$c.mark.add_Click({ $s.marked++ }); $c.save.add_Click({ $s.saved++ }); $c.list.add_MouseDoubleClick({ $s.double = "$($c.list.SelectedItem)" }); $c.name.add_KeyDown({ $s.keys++ })
$c.ask.add_Click({ $s.asked = "$([Windows.MessageBox]::Show($w, 'Really?', 'Question', 'YesNo'))" })
$later = New-Object Windows.Threading.DispatcherTimer; $later.Interval = [TimeSpan]::FromMilliseconds(900); $later.add_Tick({ $later.Stop(); $c.price.Text = 'Price is $37' }); $c.load.add_Click({ $later.Start() })
$t = New-Object Windows.Threading.DispatcherTimer; $t.Interval = [TimeSpan]::FromMilliseconds(100); $t.add_Tick($write); $t.Start()
[void]$w.ShowDialog()
