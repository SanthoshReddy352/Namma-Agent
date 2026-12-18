# Doom's setup check (26.12): a small scratch window the check opens, reads, types into and closes.
# One text box ("Doom check field"); nothing is saved anywhere. The title comes from argument 1.
param([string]$Title = "Doom setup check")
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$f = New-Object Windows.Forms.Form
$f.Text = $Title; $f.StartPosition = "Manual"; $f.TopMost = $true
$f.FormBorderStyle = "FixedToolWindow"; $f.ShowInTaskbar = $false
$wa = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$f.Size = New-Object Drawing.Size(360, 110)
$f.Location = New-Object Drawing.Point(($wa.Right - 380), ($wa.Bottom - 130))
$tb = New-Object Windows.Forms.TextBox; $tb.Location = New-Object Drawing.Point(12, 12); $tb.Width = 320
$tb.AccessibleName = "Doom check field"
$note = New-Object Windows.Forms.Label; $note.Location = New-Object Drawing.Point(12, 42); $note.Width = 320
$note.Text = "Checking Doom's setup. This closes by itself."
$f.Controls.AddRange(@($tb, $note))
$f.Add_Shown({ $f.Activate(); $tb.Focus() | Out-Null })
$t = New-Object Windows.Forms.Timer; $t.Interval = 30000; $t.Add_Tick({ $f.Close() }); $t.Start()   # never left behind
[System.Windows.Forms.Application]::Run($f)
