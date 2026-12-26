param([switch]$SelfTest, [string]$Screenshot)

$ErrorActionPreference = 'Stop'
if ($Screenshot -and !$SelfTest) { throw 'Screenshots require -SelfTest' }
if (!$SelfTest) {
    $created = $false
    $mutex = [Threading.Mutex]::new($false, 'Local\SonosPCSyncTray', [ref]$created)
    if (!$created) { $mutex.Dispose(); return }
}

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace SonosTray -Name Native -MemberDefinition @'
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    public static extern bool DestroyIcon(System.IntPtr hIcon);
'@
[Windows.Forms.Application]::EnableVisualStyles()
$statusFile = Join-Path $env:TEMP 'SonosBridge.status.json'
$logFile = Join-Path $env:TEMP 'SonosBridge.log'
$bridgeFile = Join-Path $PSScriptRoot 'sonos_bridge.py'
$taskName = 'Sonos PC Sync bridge'
$blue = '#205BCD'
$amber = '#AA5205'
$ink = '#252832'
$gray = '#565C69'
$paper = '#F4F5F8'
$states = @{
    playing      = @('Playing', $blue, 'Play', 'If the room goes quiet while PC audio is playing, try reconnecting.')
    connected    = @('Connected', $blue, 'Idle', 'The room is connected. Play something on the PC to hear it here.')
    waiting      = @('Waiting for audio', $gray, 'Idle', 'Play audio on the PC using the device shown below.')
    connecting   = @('Connecting', $blue, 'Idle', 'Allow a few seconds for Sonos to start playing.')
    retrying     = @('Retrying automatically', $amber, 'Alert', 'Check that the room is online in the Sonos app. You can retry now.')
    paused       = @('Paused', $gray, 'Pause', 'Choose Reconnect now to resume PC audio in this room.')
    other_source = @('Another source is playing', $gray, 'Pause', 'Reconnect now switches the room back to PC audio.')
    device_error = @('Audio device unavailable', $amber, 'Alert', 'Check the device in Windows Sound settings. The bridge will retry.')
    offline      = @('Bridge offline', $amber, 'Alert', 'Choose Restart bridge and wait for the room status to appear.')
}

function Read-Status($path) {
    try {
        $file = Get-Item -LiteralPath $path
        if (([datetime]::UtcNow - $file.LastWriteTimeUtc).TotalSeconds -gt 15) { return }
        # Allow the bridge to atomically replace its status while we read.
        $stream = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite, Delete')
        try {
            $reader = [IO.StreamReader]::new($stream, [Text.Encoding]::UTF8)
            try { $data = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        } finally { $stream.Dispose() }
        if ($data.state -and $data.state -ne 'offline' -and $states.ContainsKey($data.state)) { return $data }
    } catch { return }
}

function Test-BridgeCommand($process, $pythonPath) {
    # The scheduled pythonw launcher spawns python.exe with exactly one absolute argument.
    $exe = [regex]::Escape($pythonPath)
    $file = [regex]::Escape($bridgeFile)
    return $process.Name -eq 'python.exe' -and $process.ExecutablePath -eq $pythonPath -and
        $process.CommandLine -match "^\s*(?:\x22$exe\x22|$exe)\s+(?:\x22$file\x22|$file)\s*$"
}

function Restart-Bridge {
    $task = Get-ScheduledTask -TaskPath '\' -TaskName $taskName
    $launcher = $task.Actions[0]
    if ($task.Actions.Count -ne 1 -or $task.State -eq 'Disabled' -or
        (Split-Path $launcher.Execute -Leaf) -ne 'pythonw.exe' -or
        $launcher.Arguments.Trim().Trim('"') -ne $bridgeFile -or !(Test-Path -LiteralPath $bridgeFile)) {
        throw 'Check the scheduled bridge task and its script path.'
    }
    $python = Join-Path (Split-Path $launcher.Execute) 'python.exe'
    $matchesFound = @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
        Where-Object { Test-BridgeCommand $_ $python })
    if ($matchesFound.Count -gt 1) { throw 'Found several bridge processes. Check the log.' }
    if ($matchesFound.Count) {
        $process = [Diagnostics.Process]::GetProcessById($matchesFound[0].ProcessId)
        try {
            # Pin this process before rechecking its identity to prevent PID reuse.
            $null = $process.Handle
            $current = Get-CimInstance Win32_Process -Filter "ProcessId = $($process.Id)"
            if (!(Test-BridgeCommand $current $python) -or $process.HasExited) { throw 'Bridge changed. Try again.' }
            if ((Read-Status $statusFile) -and [Windows.Forms.MessageBox]::Show(
                'Restarting briefly interrupts PC audio in this room. Continue?', 'Sonos PC Sync',
                'YesNo', 'Question', 'Button2') -ne 'Yes') { return }
            $process.Kill()
            if (!$process.WaitForExit(3000)) { throw 'The bridge is still closing. Check again shortly.' }
        } finally { $process.Dispose() }
    }
    Start-ScheduledTask -InputObject $task
    Show-Notice 'Bridge start requested. Waiting for a status update.'
}

function Request-Reconnect($eventName) {
    $event = [Threading.EventWaitHandle]::OpenExisting($eventName)
    try { $null = $event.Set() } finally { $event.Dispose() }
}

function Invoke-Action($action) {
    if ($SelfTest -or [datetime]::UtcNow -lt $script:busyUntil) { return }
    $script:busyUntil = [datetime]::UtcNow.AddSeconds(12)
    Update-View (Read-Status $statusFile)
    try {
        if ($action -eq 'restart') { Restart-Bridge }
        else {
            Request-Reconnect 'Local\SonosBridgeReconnect'
            Show-Notice 'Reconnect requested. Watch the room status above.'
        }
    } catch {
        $script:busyUntil = [datetime]::MinValue
        if ($action -eq 'restart') { Show-Notice "Restart failed. $($_.Exception.Message)" }
        else { Show-Notice 'Could not reach the bridge. Try Restart bridge.' }
    }
}

function New-Badge($color, $symbol) {
    $bitmap = [Drawing.Bitmap]::new(64,64)
    $g = [Drawing.Graphics]::FromImage($bitmap)
    $g.SmoothingMode = 'AntiAlias'
    $brush = [Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml($color))
    $g.FillEllipse($brush, 1, 1, 62, 62)
    $white = [Drawing.Brushes]::White
    switch ($symbol) {
        Play  { $g.FillPolygon($white, [Drawing.Point[]]@('24,15','24,49','49,32')) }
        Alert { $g.FillRectangle($white,28,12,8,25); $g.FillEllipse($white,27,41,10,10) }
        Pause { foreach ($x in 20,36) { $g.FillRectangle($white,$x,18,8,28) } }
        Idle  { foreach ($x in 13,27,41) { $g.FillEllipse($white,$x,27,10,10) } }
    }
    $handle = $bitmap.GetHicon()
    try { return [Drawing.Icon]::FromHandle($handle).Clone() }
    finally {
        $null = [SonosTray.Native]::DestroyIcon($handle)
        $g.Dispose()
        $bitmap.Dispose()
        $brush.Dispose()
    }
}

function New-Label($parent, $x, $y, $w, $h, $size, $color, $style = 'Regular') {
    $label = [Windows.Forms.Label]::new()
    $label.SetBounds($x,$y,$w,$h)
    $label.Font = [Drawing.Font]::new('Segoe UI', $size, [Drawing.FontStyle]$style)
    $label.ForeColor = [Drawing.ColorTranslator]::FromHtml($color)
    $label.UseMnemonic = $false
    $label.AutoEllipsis = $true
    $parent.Controls.Add($label)
    return $label
}

function New-Button($title, $x, $w, $background, $foreground, $action) {
    $button = [Windows.Forms.Button]::new()
    $button.SetBounds($x,452,$w,38)
    $button.Text = $title
    $button.FlatStyle = 'Flat'
    $button.FlatAppearance.BorderSize = 0
    $button.BackColor = [Drawing.ColorTranslator]::FromHtml($background)
    $button.ForeColor = [Drawing.ColorTranslator]::FromHtml($foreground)
    $button.Add_Click($action)
    $form.Controls.Add($button)
    return $button
}

$badges = @{}
foreach ($state in $states.Keys) { $badges[$state] = New-Badge $states[$state][1] $states[$state][2] }
$form = [Windows.Forms.Form]::new()
$form.Text = 'Sonos PC Sync'
$form.Font = [Drawing.Font]::new('Segoe UI', 10)
$form.FormBorderStyle = 'FixedSingle'
$form.MaximizeBox = $false
$form.StartPosition = 'CenterScreen'
$form.BackColor = [Drawing.ColorTranslator]::FromHtml($paper)
$form.ClientSize = [Drawing.Size]::new(440,510)
$graphics = $form.CreateGraphics()
$scaleFactor = $graphics.DpiX / 96
$graphics.Dispose()
$form.Add_FormClosing({
    if ($_.CloseReason -eq 'UserClosing') { $_.Cancel = $true; $form.Hide() }
})
$badge = [Windows.Forms.PictureBox]::new()
$badge.SetBounds(22,23,38,38)
$badge.SizeMode = 'Zoom'
$form.Controls.Add($badge)
$title = New-Label $form 72 14 354 33 16 $ink Bold
$detail = New-Label $form 73 49 344 48 10 $gray
$panel = [Windows.Forms.Panel]::new()
$panel.SetBounds(22,105,396,256)
$panel.BackColor = [Drawing.Color]::White
$form.Controls.Add($panel)
$values = @()
$row = 0
foreach ($caption in 'Room','PC device','Default output','Audio detected','Streaming','Sonos host','Retry attempts','Last success','Last error') {
    $y = 12 + $row * 25
    (New-Label $panel 12 $y 122 24 9.5 $gray).Text = $caption
    $values += New-Label $panel 138 $y 245 $(if ($row -eq 8) { 42 } else { 24 }) 9.5 $ink
    $row++
}
$help = New-Label $form 21 375 398 68 10 $ink
$connect = New-Button 'Reconnect now' 22 146 $blue 'White' { Invoke-Action 'reconnect' }
$restart = New-Button 'Restart bridge' 178 137 '#E1E4EB' $ink { Invoke-Action 'restart' }
$log = New-Button 'Open log' 325 93 'White' $blue {
    if (!$SelfTest) { Open-BridgeLog }
}
$tips = [Windows.Forms.ToolTip]::new()
$menu = [Windows.Forms.ContextMenuStrip]::new()
$summary = $menu.Items.Add('Sonos PC Sync')
$summary.Enabled = $false
$null = $menu.Items.Add('Show diagnostics', $null, { Show-Diagnostics })
$null = $menu.Items.Add([Windows.Forms.ToolStripSeparator]::new())
$retryItem = $menu.Items.Add('Reconnect now', $null, { Invoke-Action 'reconnect' })
$restartItem = $menu.Items.Add('Restart bridge', $null, { Invoke-Action 'restart' })
$null = $menu.Items.Add('Open log', $null, { if (!$SelfTest) { Open-BridgeLog } })
$tray = [Windows.Forms.NotifyIcon]::new()
$tray.ContextMenuStrip = $menu
$tray.Add_MouseClick({ if ($_.Button -eq 'Left') { Show-Diagnostics } })
$script:busyUntil = $script:noticeUntil = [datetime]::MinValue
if ($scaleFactor -ne 1) { $form.Scale([Drawing.SizeF]::new($scaleFactor,$scaleFactor)) }

function Show-Diagnostics {
    $form.WindowState = 'Normal'
    $form.Show()
    $form.Activate()
}

function Show-Notice($message) {
    $script:noticeUntil = [datetime]::UtcNow.AddSeconds(10)
    $help.Text = $message
    $tips.SetToolTip($help, $message)
    Show-Diagnostics
}

function Open-BridgeLog {
    if (Test-Path -LiteralPath $logFile -PathType Leaf) {
        Start-Process "$env:WINDIR\System32\notepad.exe" -ArgumentList ('"' + $logFile + '"')
    } else { Show-Notice 'The bridge has not written a log yet.' }
}

function Update-View($data) {
    $key = if ($data) { $data.state } else { 'offline' }
    if ($key -eq 'playing' -and !$data.signal) { $key = 'connected' }
    $name, $color, $symbol, $advice = $states[$key]
    if ($script:lastKey -ne $key) {
        $script:lastKey = $key
        $form.Icon = $tray.Icon = $badges[$key]
        if ($badge.Image) { $badge.Image.Dispose() }
        $badge.Image = $badges[$key].ToBitmap()
        $title.ForeColor = [Drawing.ColorTranslator]::FromHtml($color)
        $title.Text = $name
    }
    $tooltip = "Sonos PC Sync  |  $name"
    if ($data.room) { $tooltip += "  |  $($data.room)" }
    $tooltip = $tooltip.Substring(0, [math]::Min(63,$tooltip.Length))
    if ($tray.Text -ne $tooltip) {
        $tray.Text = $tooltip
        $summary.Text = $tooltip.Replace('&','&&')
    }
    $description = if (!$data) { 'No fresh status from the bridge in the last 15 seconds.' }
        elseif ($key -eq 'connected') { 'Waiting for sound from the PC.' }
        else { $data.detail }
    if ($detail.Text -ne $description) {
        $detail.Text = $description
        $tips.SetToolTip($detail, $detail.Text)
    }
    $yesNo = @('No', 'Yes')
    $items = @($data.room, $data.device, $yesNo[[int]$data.selected], $yesNo[[int]$data.signal],
        $yesNo[[int]$data.streaming], $data.host, $data.attempts, $data.last_success, $data.last_error)
    for ($i = 0; $i -lt $values.Count; $i++) {
        $value = if (!$data) { 'Unknown' } elseif ("$($items[$i])") { "$($items[$i])" } else { 'None' }
        if ($values[$i].Text -ne $value) {
            $values[$i].Text = $value
            $tips.SetToolTip($values[$i], $value)
        }
    }
    $now = [datetime]::UtcNow
    if ($now -ge $script:noticeUntil -and $help.Text -ne $advice) {
        $help.Text = $advice
        $tips.SetToolTip($help, $advice)
    }
    $connect.Enabled = $retryItem.Enabled = ($null -ne $data -and $now -ge $script:busyUntil)
    $restart.Enabled = $restartItem.Enabled = ($now -ge $script:busyUntil)
}

function Test-TrayActions {
    $python = 'C:\Test Python\python.exe'
    $example = [pscustomobject]@{ Name = 'python.exe'; ExecutablePath = $python; CommandLine = """$python"" ""$bridgeFile""" }
    if (!(Test-BridgeCommand $example $python)) { throw 'Bridge command rejected' }
    foreach ($line in "$python $bridgeFile --select", "$python $bridgeFile.bak", "$python sonos_bridge.py", "$python -c $bridgeFile") {
        $example.CommandLine = $line
        if (Test-BridgeCommand $example $python) { throw 'Unrelated process matched' }
    }
    $unique = [guid]::NewGuid().ToString()
    $eventName = "Local\SonosTrayTest$unique"
    $testEvent = [Threading.EventWaitHandle]::new($false,'AutoReset',$eventName)
    try {
        Request-Reconnect $eventName
        if (!$testEvent.WaitOne(50) -or $testEvent.WaitOne(0)) { throw 'Reconnect signal failed' }
    } finally { $testEvent.Dispose() }
    $fixture = Join-Path $env:TEMP "SonosTrayTest$unique.json"
    try {
        [IO.File]::WriteAllText($fixture, '{"state":"waiting"}')
        if ((Read-Status $fixture).state -ne 'waiting') { throw 'Fresh sample rejected' }
        [IO.File]::SetLastWriteTimeUtc($fixture,[datetime]::UtcNow.AddSeconds(-16))
        if (Read-Status $fixture) { throw 'Stale sample accepted' }
    } finally { [IO.File]::Delete($fixture) }
}

$timer = [Windows.Forms.Timer]::new()
try {
    if ($SelfTest) {
        Test-TrayActions
        $sample = [pscustomobject]@{
            room = 'Office'; device = 'Sonos Desk'; host = '192.0.2.20'; attempts = 3
            selected = $true; signal = $true; streaming = $false; last_success = '4:12 PM'
            last_error = 'The speaker did not respond in time.'
            state = 'retrying'; detail = 'PC audio is ready. Waiting for Office to respond.'
        }
        foreach ($state in $states.Keys) {
            $sample.state = $state
            Update-View $sample
            if ($title.Text -ne $states[$state][0] -or !$tray.Icon) { throw "Bad state $state" }
        }
        $sample.state = 'playing'
        $sample.signal = $false
        Update-View $sample
        if ($title.Text -ne 'Connected') { throw 'Incorrect silent status' }
        $sample.signal = $true
        Update-View $null
        if ($connect.Enabled -or !$restart.Enabled -or $values[0].Text -ne 'Unknown') { throw 'Bad offline controls' }
        $sample.state = 'retrying'
        Update-View $sample
        if (!$connect.Enabled -or $values[0].Text -ne 'Office' -or $tray.Visible) { throw 'Bad retry view' }
        if ($Screenshot) {
            $image = [Drawing.Bitmap]::new($form.Width, $form.Height)
            try {
                foreach ($control in @($form, $panel) + $form.Controls + $panel.Controls) { $null = $control.Handle }
                $form.DrawToBitmap($image, [Drawing.Rectangle]::new(0,0,$form.Width,$form.Height))
                $image.Save($Screenshot, [Drawing.Imaging.ImageFormat]::Png)
            } finally { $image.Dispose() }
        }
        'Tray self-test passed'
    } else {
        Update-View (Read-Status $statusFile)
        $tray.Visible = $true
        $timer.Interval = 1500
        $timer.Add_Tick({ Update-View (Read-Status $statusFile) })
        $timer.Start()
        [Windows.Forms.Application]::Run()
    }
} finally {
    $timer.Dispose()
    $tray.Dispose()
    $menu.Dispose()
    $tips.Dispose()
    $form.Dispose()
    foreach ($icon in $badges.Values) { $icon.Dispose() }
    if (!$SelfTest) { $mutex.Dispose() }
}
