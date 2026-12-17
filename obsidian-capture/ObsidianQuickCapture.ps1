param(
    [switch]$SelfTest
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

Add-Type @"
using System;
using System.Runtime.InteropServices;

public static class NativeHotkey {
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool UnregisterHotKey(IntPtr hWnd, int id);

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);
}
"@

$script:AppRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$script:WorkerScript = Join-Path $script:AppRoot "capture_worker.py"
$script:DataDir = Join-Path $env:LOCALAPPDATA "ObsidianQuickCapture"
$script:ConfigPath = Join-Path $script:DataDir "config.json"
$script:LogDir = Join-Path $script:DataDir "logs"
$script:JobsDir = Join-Path $script:DataDir "jobs"
$script:RecoveryDir = Join-Path $script:DataDir "recovery"
$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

New-Item -ItemType Directory -Path $script:DataDir -Force | Out-Null
New-Item -ItemType Directory -Path $script:LogDir -Force | Out-Null
New-Item -ItemType Directory -Path $script:JobsDir -Force | Out-Null
New-Item -ItemType Directory -Path $script:RecoveryDir -Force | Out-Null

$script:Mutex = $null
$script:CreatedNew = $false
$mutexName = if ($SelfTest) {
    "Local\ObsidianQuickCapture.SelfTest.$PID"
}
else {
    "Local\ObsidianQuickCapture.Singleton"
}
$activationEventName = if ($SelfTest) {
    "Local\ObsidianQuickCapture.Activate.SelfTest.$PID"
}
else {
    "Local\ObsidianQuickCapture.Activate"
}
$script:ActivateEvent = [System.Threading.EventWaitHandle]::new(
    $false,
    [System.Threading.EventResetMode]::AutoReset,
    $activationEventName
)
$script:Mutex = [System.Threading.Mutex]::new(
    $true,
    $mutexName,
    [ref]$script:CreatedNew
)
if (-not $script:CreatedNew) {
    $script:ActivateEvent.Set() | Out-Null
    $script:ActivateEvent.Dispose()
    exit
}

$script:Config = [ordered]@{
    vault_path = "$env:USERPROFILE\Desktop\Universe storage"
    model = "qwen2.5:7b-instruct"
    hotkey = "Ctrl+Alt+V"
    hotkey_version = 2
    auto_process_paste = $true
    open_obsidian_after_save = $true
    ollama_url = "http://127.0.0.1:11434"
    obsidian_exe = "$env:LOCALAPPDATA\Programs\Obsidian\Obsidian.exe"
}

function Write-AppLog {
    param([string]$Message)
    try {
        $line = "{0:yyyy-MM-dd HH:mm:ss} {1}`r`n" -f (Get-Date), $Message
        [System.IO.File]::AppendAllText(
            (Join-Path $script:LogDir "ui.log"),
            $line,
            $script:Utf8NoBom
        )
    }
    catch {
    }
}

function Load-Config {
    if (-not (Test-Path -LiteralPath $script:ConfigPath)) {
        Save-Config
        return
    }
    try {
        $loaded = Get-Content -LiteralPath $script:ConfigPath -Raw -Encoding UTF8 |
            ConvertFrom-Json
        $hasHotkeyVersion = $null -ne $loaded.hotkey_version
        foreach ($key in @($script:Config.Keys)) {
            if ($null -ne $loaded.$key) {
                $script:Config[$key] = $loaded.$key
            }
        }
        if (-not $hasHotkeyVersion -and $script:Config.hotkey -eq "Ctrl+Shift+V") {
            $script:Config.hotkey = "Ctrl+Alt+V"
            $script:Config.hotkey_version = 2
            Save-Config
            Write-AppLog "Migrated unavailable default hotkey to Ctrl+Alt+V"
        }
    }
    catch {
        Write-AppLog "Config load failed: $($_.Exception.Message)"
    }
}

function Save-Config {
    $json = $script:Config | ConvertTo-Json -Depth 8
    [System.IO.File]::WriteAllText($script:ConfigPath, $json, $script:Utf8NoBom)
}

function Find-Python {
    $command = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        return $command.Source
    }
    $fallback = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"
    if (Test-Path -LiteralPath $fallback) {
        return $fallback
    }
    throw "未找到 Python。"
}

function Get-Brush {
    param([string]$Color)
    $converter = New-Object System.Windows.Media.BrushConverter
    return $converter.ConvertFromString($Color)
}

$script:BrushText = Get-Brush "#f2f4f8"
$script:BrushMuted = Get-Brush "#a5adba"
$script:BrushAccent = Get-Brush "#7c9cff"
$script:BrushSuccess = Get-Brush "#6dd6a0"
$script:BrushWarning = Get-Brush "#f2bd68"
$script:BrushError = Get-Brush "#ff7f8c"

Load-Config

$mainXaml = @'
<Window
    xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
    Title="Obsidian Quick Capture"
    Width="820"
    Height="650"
    MinWidth="680"
    MinHeight="520"
    WindowStartupLocation="CenterScreen"
    Background="#111318"
    FontFamily="Microsoft YaHei UI"
    Foreground="#f2f4f8">
  <Window.Resources>
    <Style TargetType="Button">
      <Setter Property="Foreground" Value="#f2f4f8"/>
      <Setter Property="Background" Value="#191c23"/>
      <Setter Property="BorderThickness" Value="0"/>
      <Setter Property="Padding" Value="14,9"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="FontSize" Value="13"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border
                x:Name="ButtonBorder"
                Background="{TemplateBinding Background}"
                Padding="{TemplateBinding Padding}"
                CornerRadius="7">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="ButtonBorder" Property="Opacity" Value="0.82"/>
              </Trigger>
              <Trigger Property="IsPressed" Value="True">
                <Setter TargetName="ButtonBorder" Property="Opacity" Value="0.65"/>
              </Trigger>
              <Trigger Property="IsEnabled" Value="False">
                <Setter TargetName="ButtonBorder" Property="Opacity" Value="0.45"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>
    <Style x:Key="PrimaryButton" TargetType="Button" BasedOn="{StaticResource {x:Type Button}}">
      <Setter Property="Background" Value="#7c9cff"/>
      <Setter Property="Foreground" Value="#10131a"/>
      <Setter Property="FontWeight" Value="Bold"/>
      <Setter Property="Padding" Value="22,11"/>
    </Style>
    <Style x:Key="StatusButton" TargetType="Button" BasedOn="{StaticResource {x:Type Button}}">
      <Setter Property="Padding" Value="12,6"/>
      <Setter Property="FontSize" Value="12"/>
    </Style>
    <Style TargetType="TextBox">
      <Setter Property="Background" Value="#20242d"/>
      <Setter Property="Foreground" Value="#f2f4f8"/>
      <Setter Property="CaretBrush" Value="#f2f4f8"/>
      <Setter Property="SelectionBrush" Value="#637fde"/>
      <Setter Property="BorderThickness" Value="0"/>
      <Setter Property="Padding" Value="16"/>
      <Setter Property="FontSize" Value="15"/>
    </Style>
    <Style TargetType="ComboBox">
      <Setter Property="Background" Value="#20242d"/>
      <Setter Property="Foreground" Value="#111318"/>
      <Setter Property="Padding" Value="8"/>
      <Setter Property="FontSize" Value="13"/>
    </Style>
    <Style TargetType="CheckBox">
      <Setter Property="Foreground" Value="#f2f4f8"/>
      <Setter Property="FontSize" Value="13"/>
      <Setter Property="Margin" Value="0,7"/>
    </Style>
    <Style TargetType="ProgressBar">
      <Setter Property="Height" Value="4"/>
      <Setter Property="Width" Value="120"/>
      <Setter Property="Foreground" Value="#7c9cff"/>
      <Setter Property="Background" Value="#20242d"/>
      <Setter Property="BorderThickness" Value="0"/>
    </Style>
  </Window.Resources>
  <Grid Margin="24">
    <Grid.RowDefinitions>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="*"/>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="Auto"/>
    </Grid.RowDefinitions>

    <Grid Grid.Row="0" Margin="4,0,4,18">
      <Grid.ColumnDefinitions>
        <ColumnDefinition Width="*"/>
        <ColumnDefinition Width="Auto"/>
      </Grid.ColumnDefinitions>
      <StackPanel>
        <TextBlock Text="Quick Capture" FontSize="27" FontWeight="Bold"/>
        <TextBlock Text="粘贴内容，自动整理并归档到 AI-OS" Foreground="#a5adba" Margin="0,5,0,0"/>
      </StackPanel>
      <StackPanel Grid.Column="1" Orientation="Horizontal" VerticalAlignment="Top">
        <Button x:Name="SettingsButton" Content="设置" Style="{StaticResource StatusButton}" Margin="0,0,8,0"/>
        <Button x:Name="ExitButton" Content="退出" Style="{StaticResource StatusButton}"/>
      </StackPanel>
    </Grid>

    <Border Grid.Row="1" Background="#191c23" CornerRadius="8" Padding="16,11" Margin="0,0,0,14">
      <Grid>
        <Grid.ColumnDefinitions>
          <ColumnDefinition Width="*"/>
          <ColumnDefinition Width="Auto"/>
        </Grid.ColumnDefinitions>
        <TextBlock x:Name="HotkeyLabel" Text="全局快捷键  正在注册…" Foreground="#7c9cff" FontWeight="Bold"/>
        <TextBlock Grid.Column="1" Text="本地 AI · 内容不上传" Foreground="#a5adba" FontSize="12"/>
      </Grid>
    </Border>

    <Border Grid.Row="2" Background="#191c23" CornerRadius="10" Padding="16" Margin="0,0,0,14">
      <Grid>
        <Grid.RowDefinitions>
          <RowDefinition Height="Auto"/>
          <RowDefinition Height="*"/>
        </Grid.RowDefinitions>
        <Grid Margin="2,0,2,10">
          <Grid.ColumnDefinitions>
            <ColumnDefinition Width="*"/>
            <ColumnDefinition Width="Auto"/>
          </Grid.ColumnDefinitions>
          <TextBlock Text="粘贴文字，或粘贴/选择文件" FontWeight="Bold" FontSize="13"/>
          <TextBlock x:Name="AutoModeLabel" Grid.Column="1" Text="粘贴后自动整理" Foreground="#6dd6a0" FontSize="12"/>
        </Grid>
        <TextBox
            x:Name="InputBox"
            Grid.Row="1"
            AcceptsReturn="True"
            AcceptsTab="True"
            TextWrapping="Wrap"
            VerticalScrollBarVisibility="Auto"
            VerticalContentAlignment="Top"
            SpellCheck.IsEnabled="False"
            FontFamily="Microsoft YaHei UI"
            Padding="16,14"/>
      </Grid>
    </Border>

    <Grid Grid.Row="3" Margin="2,0,2,0">
      <Grid.ColumnDefinitions>
        <ColumnDefinition Width="*"/>
        <ColumnDefinition Width="Auto"/>
      </Grid.ColumnDefinitions>
      <StackPanel Orientation="Horizontal">
        <Button x:Name="ChooseFilesButton" Content="选择文件" Margin="0,0,10,0"/>
        <Button x:Name="PasteButton" Content="从剪贴板粘贴"/>
      </StackPanel>
      <Button x:Name="SubmitButton" Grid.Column="1" Content="整理并归档" Style="{StaticResource PrimaryButton}"/>
    </Grid>

    <Grid Grid.Row="4" Margin="4,12,4,0">
      <Grid.ColumnDefinitions>
        <ColumnDefinition Width="*"/>
        <ColumnDefinition Width="Auto"/>
        <ColumnDefinition Width="Auto"/>
        <ColumnDefinition Width="Auto"/>
      </Grid.ColumnDefinitions>
      <TextBlock
          x:Name="StatusText"
          Text="准备就绪。"
          Foreground="#a5adba"
          VerticalAlignment="Center"
          TextTrimming="CharacterEllipsis"/>
      <ProgressBar x:Name="Progress" Grid.Column="1" IsIndeterminate="True" Visibility="Collapsed" Margin="8,0,0,0"/>
      <Button x:Name="OpenButton" Grid.Column="2" Content="打开笔记" Foreground="#7c9cff" Style="{StaticResource StatusButton}" Visibility="Collapsed" Margin="8,0,0,0"/>
      <Button x:Name="UndoButton" Grid.Column="3" Content="撤销" Foreground="#f2bd68" Style="{StaticResource StatusButton}" Visibility="Collapsed" Margin="8,0,0,0"/>
    </Grid>
  </Grid>
</Window>
'@

$window = [System.Windows.Markup.XamlReader]::Parse($mainXaml)
$iconPath = Join-Path $script:AppRoot "assets\app.ico"
if (Test-Path -LiteralPath $iconPath) {
    $window.Icon = [System.Windows.Media.Imaging.BitmapImage]::new(
        [Uri]::new($iconPath, [UriKind]::Absolute)
    )
}
$inputBox = $window.FindName("InputBox")
$statusText = $window.FindName("StatusText")
$progress = $window.FindName("Progress")
$submitButton = $window.FindName("SubmitButton")
$chooseFilesButton = $window.FindName("ChooseFilesButton")
$pasteButton = $window.FindName("PasteButton")
$openButton = $window.FindName("OpenButton")
$undoButton = $window.FindName("UndoButton")
$settingsButton = $window.FindName("SettingsButton")
$exitButton = $window.FindName("ExitButton")
$hotkeyLabel = $window.FindName("HotkeyLabel")
$autoModeLabel = $window.FindName("AutoModeLabel")

$script:Busy = $false
$script:AllowExit = $false
$script:CurrentJob = $null
$script:CurrentKind = $null
$script:LastResult = $null
$script:LastRelativePath = $null
$script:WorkerProcess = $null
$script:HwndSource = $null
$script:HotkeyHandle = [IntPtr]::Zero
$script:HotkeyId = 1
$script:HotkeyRegistered = $false
$script:ActiveHotkey = ""

function Set-Status {
    param([string]$Message, $Color = $script:BrushMuted)
    $statusText.Text = $Message
    $statusText.Foreground = $Color
}

function Update-AutoModeLabel {
    if ([bool]$script:Config.auto_process_paste) {
        $autoModeLabel.Text = "粘贴后自动整理"
        $autoModeLabel.Foreground = $script:BrushSuccess
    }
    else {
        $autoModeLabel.Text = "点击按钮开始整理"
        $autoModeLabel.Foreground = $script:BrushMuted
    }
}

function Convert-HotkeyToBinding {
    param([string]$Hotkey)
    if ([string]::IsNullOrWhiteSpace($Hotkey)) {
        throw "快捷键不能为空。"
    }
    $modifiers = 0x4000
    $keyCode = $null
    $labels = New-Object System.Collections.Generic.List[string]
    foreach ($rawPart in ($Hotkey -split "\+")) {
        $part = $rawPart.Trim()
        if ([string]::IsNullOrWhiteSpace($part)) {
            continue
        }
        $partLower = $part.ToLowerInvariant()
        if ($partLower -in @("ctrl", "control")) {
            $modifiers = $modifiers -bor 0x0002
            $labels.Add("Ctrl")
            continue
        }
        if ($partLower -eq "alt") {
            $modifiers = $modifiers -bor 0x0001
            $labels.Add("Alt")
            continue
        }
        if ($partLower -eq "shift") {
            $modifiers = $modifiers -bor 0x0004
            $labels.Add("Shift")
            continue
        }
        if ($partLower -eq "win") {
            $modifiers = $modifiers -bor 0x0008
            $labels.Add("Win")
            continue
        }
        if ($null -ne $keyCode) {
            throw "快捷键只能包含一个主按键。"
        }
        $enumName = if ($partLower -eq "space") {
            "Space"
        }
        elseif ($partLower -eq "enter") {
            "Enter"
        }
        elseif ($partLower -eq "tab") {
            "Tab"
        }
        else {
            $part.ToUpperInvariant()
        }
        try {
            $key = [System.Enum]::Parse(
                [System.Windows.Forms.Keys],
                $enumName,
                $true
            )
        }
        catch {
            throw "无法识别快捷键按键：$part"
        }
        if (([int]$key -band 0xFFFF) -eq 0) {
            throw "无法识别快捷键按键：$part"
        }
        $keyCode = [uint32]([int]$key -band 0xFFFF)
        $labels.Add($enumName)
    }
    if ($null -eq $keyCode) {
        throw "快捷键缺少主按键，例如 Ctrl+Alt+V。"
    }
    if (($modifiers -band 0x000F) -eq 0) {
        throw "快捷键必须至少包含 Ctrl、Alt、Shift 或 Win 之一。"
    }
    return [pscustomobject]@{
        Text = $labels -join " + "
        Modifiers = [uint32]$modifiers
        KeyCode = [uint32]$keyCode
    }
}

function Set-HotkeyLabel {
    param([string]$Text, [bool]$Warning = $false)
    $hotkeyLabel.Text = if ($Warning) { $Text } else { "全局快捷键  $Text" }
    $hotkeyLabel.Foreground = if ($Warning) { $script:BrushWarning } else { $script:BrushAccent }
}

function Register-CaptureHotkey {
    param([string]$Preferred)
    if ($script:HotkeyHandle -eq [IntPtr]::Zero) {
        return $false
    }
    if ($script:HotkeyRegistered) {
        [void][NativeHotkey]::UnregisterHotKey($script:HotkeyHandle, $script:HotkeyId)
        $script:HotkeyRegistered = $false
    }

    $attempts = New-Object System.Collections.Generic.List[string]
    foreach ($item in @($Preferred, "Ctrl+Alt+V", "Ctrl+Shift+Space", "Alt+Shift+V")) {
        if (-not [string]::IsNullOrWhiteSpace($item) -and -not $attempts.Contains($item)) {
            $attempts.Add($item)
        }
    }

    foreach ($candidate in $attempts) {
        try {
            $binding = Convert-HotkeyToBinding $candidate
            $registered = [NativeHotkey]::RegisterHotKey(
                $script:HotkeyHandle,
                $script:HotkeyId,
                $binding.Modifiers,
                $binding.KeyCode
            )
            if ($registered) {
                $script:HotkeyRegistered = $true
                $script:ActiveHotkey = $binding.Text
                Set-HotkeyLabel $binding.Text
                Write-AppLog "Global hotkey registered: $($binding.Text)"
                if ($candidate -ne $Preferred) {
                    Set-Status (
                        "原快捷键 {0} 被占用，已自动启用 {1}。" -f $Preferred, $binding.Text
                    ) $script:BrushWarning
                }
                else {
                    Set-Status (
                        "准备就绪。按 {0} 随时唤起。" -f $binding.Text
                    ) $script:BrushMuted
                }
                return $true
            }
            $errorCode = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
            Write-AppLog "Global hotkey failed: $candidate (Win32 $errorCode)"
        }
        catch {
            Write-AppLog "Global hotkey parse failed: $candidate - $($_.Exception.Message)"
        }
    }

    Set-HotkeyLabel "快捷键注册失败，请在设置中更换" $true
    Set-Status "没有可用的全局快捷键。请点击设置更换为其他组合。" $script:BrushWarning
    return $false
}

function Show-CaptureWindow {
    $window.Show()
    $window.WindowState = [System.Windows.WindowState]::Normal
    $window.Topmost = $true
    $window.Topmost = $false
    $window.Activate()
    try {
        $helper = New-Object System.Windows.Interop.WindowInteropHelper($window)
        [void][NativeHotkey]::SetForegroundWindow($helper.Handle)
    }
    catch {
        Write-AppLog "SetForegroundWindow failed: $($_.Exception.Message)"
    }
    $inputBox.Focus() | Out-Null
}

function Set-Busy {
    param([bool]$Value)
    $script:Busy = $Value
    $submitButton.IsEnabled = -not $Value
    $chooseFilesButton.IsEnabled = -not $Value
    $pasteButton.IsEnabled = -not $Value
    if ($Value) {
        $progress.Visibility = [System.Windows.Visibility]::Visible
    }
    else {
        $progress.Visibility = [System.Windows.Visibility]::Collapsed
    }
}

function New-JobFile {
    param([hashtable]$Value)
    $jobDir = Join-Path $script:JobsDir ([guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $jobDir -Force | Out-Null
    $jobPath = Join-Path $jobDir "job.json"
    $json = $Value | ConvertTo-Json -Depth 10
    [System.IO.File]::WriteAllText($jobPath, $json, $script:Utf8NoBom)
    return [pscustomobject]@{
        Directory = $jobDir
        JobPath = $jobPath
    }
}

function Start-Worker {
    param(
        [string]$Kind,
        [string]$Text = "",
        [string[]]$Files = @(),
        [string[]]$CleanupFiles = @(),
        [string]$UndoPath = ""
    )
    if ($script:Busy) {
        return
    }
    $jobValue = [ordered]@{
        mode = $Kind
        vault = [string]$script:Config.vault_path
        model = [string]$script:Config.model
        data_dir = $script:DataDir
        text = $Text
        files = @($Files)
        cleanup_files = @($CleanupFiles)
        path = $UndoPath
    }
    $job = New-JobFile -Value $jobValue
    $python = Find-Python
    $processInfo = New-Object System.Diagnostics.ProcessStartInfo
    $processInfo.FileName = $python
    $processInfo.Arguments = '"{0}" --job "{1}"' -f $script:WorkerScript, $job.JobPath
    $processInfo.WorkingDirectory = $script:AppRoot
    $processInfo.UseShellExecute = $false
    $processInfo.CreateNoWindow = $true
    $processInfo.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    $processInfo.RedirectStandardOutput = $true
    $processInfo.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $processInfo
    [void]$process.Start()
    $process.BeginOutputReadLine()
    $process.BeginErrorReadLine()
    $script:WorkerProcess = $process
    $script:CurrentJob = $job.Directory
    $script:CurrentKind = $Kind
    $script:LastResult = $null
    $openButton.Visibility = [System.Windows.Visibility]::Collapsed
    $undoButton.Visibility = [System.Windows.Visibility]::Collapsed
    Set-Busy $true
    if ($Kind -eq "undo") {
        Set-Status "正在撤销归档…"
    }
    else {
        Set-Status "正在读取内容…"
    }
}

function Start-Capture {
    param(
        [string]$Text = "",
        [string[]]$Files = @(),
        [string[]]$CleanupFiles = @(),
        [string]$SourceLabel = "内容"
    )
    if ($script:Busy) {
        return
    }
    if ([string]::IsNullOrWhiteSpace($Text) -and @($Files).Count -eq 0) {
        Set-Status "没有可整理的内容。" $script:BrushWarning
        return
    }
    Set-Status "正在准备${SourceLabel}…"
    Start-Worker -Kind "capture" -Text $Text -Files $Files -CleanupFiles $CleanupFiles
}

function Get-ClipboardCapture {
    if ([System.Windows.Clipboard]::ContainsImage()) {
        $imagePath = Join-Path $env:TEMP ("oqc-{0}.png" -f [guid]::NewGuid().ToString("N"))
        $bitmap = [System.Windows.Clipboard]::GetImage()
        $encoder = New-Object System.Windows.Media.Imaging.PngBitmapEncoder
        $encoder.Frames.Add([System.Windows.Media.Imaging.BitmapFrame]::Create($bitmap))
        $stream = [System.IO.File]::Open(
            $imagePath,
            [System.IO.FileMode]::Create,
            [System.IO.FileAccess]::Write
        )
        try {
            $encoder.Save($stream)
        }
        finally {
            $stream.Dispose()
        }
        return [pscustomobject]@{
            Text = ""
            Files = @($imagePath)
            CleanupFiles = @($imagePath)
            Label = "截图"
        }
    }
    if ([System.Windows.Clipboard]::ContainsFileDropList()) {
        $files = @([System.Windows.Clipboard]::GetFileDropList()) |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf }
        if ($files.Count -gt 0) {
            return [pscustomobject]@{ Text = ""; Files = $files; CleanupFiles = @(); Label = "文件" }
        }
    }
    if ([System.Windows.Clipboard]::ContainsText()) {
        $text = [System.Windows.Clipboard]::GetText()
        $nonEmpty = @($text -split "`r?`n" | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        $allFiles = $nonEmpty.Count -gt 0
        foreach ($line in $nonEmpty) {
            $candidate = $line.Trim().Trim('"')
            if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {
                $allFiles = $false
                break
            }
        }
        if ($allFiles) {
            $files = @($nonEmpty | ForEach-Object { $_.Trim().Trim('"') })
            return [pscustomobject]@{ Text = ""; Files = $files; CleanupFiles = @(); Label = "文件" }
        }
        return [pscustomobject]@{ Text = $text; Files = @(); CleanupFiles = @(); Label = "文字" }
    }
    return $null
}

function Capture-Clipboard {
    if ($script:Busy) {
        return
    }
    try {
        $capture = Get-ClipboardCapture
        if ($null -eq $capture) {
            Set-Status "剪贴板中没有可导入的内容。" $script:BrushWarning
            return
        }
        if (-not [string]::IsNullOrWhiteSpace($capture.Text)) {
            $inputBox.Text = $capture.Text
        }
        Start-Capture -Text $capture.Text -Files $capture.Files -CleanupFiles $capture.CleanupFiles -SourceLabel $capture.Label
    }
    catch {
        Write-AppLog "Clipboard failed: $($_.Exception.ToString())"
        Set-Status "读取剪贴板失败：$($_.Exception.Message)" $script:BrushError
    }
}

function Submit-Text {
    if ($script:Busy) {
        return
    }
    $text = $inputBox.Text.Trim()
    if ([string]::IsNullOrWhiteSpace($text)) {
        Capture-Clipboard
        return
    }
    $lines = @($text -split "`r?`n" | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    $files = @()
    foreach ($line in $lines) {
        $candidate = $line.Trim().Trim('"')
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            $files = @()
            break
        }
        $files += $candidate
    }
    if ($lines.Count -gt 0 -and $files.Count -eq $lines.Count) {
        Start-Capture -Files $files -SourceLabel "文件"
    }
    else {
        Start-Capture -Text $text -SourceLabel "文字"
    }
}

function Start-FileSelection {
    if ($script:Busy) {
        return
    }
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = "选择要导入 Obsidian 的内容"
    $dialog.Multiselect = $true
    $dialog.Filter = "支持的文件|*.md;*.txt;*.pdf;*.docx;*.doc;*.pptx;*.xlsx;*.xlsm;*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.csv;*.html;*.htm;*.json;*.yaml;*.yml|所有文件|*.*"
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        Start-Capture -Files @($dialog.FileNames) -SourceLabel "文件"
    }
}

function Find-ObsidianExecutable {
    $configured = [string]$script:Config.obsidian_exe
    if (-not [string]::IsNullOrWhiteSpace($configured) -and
        (Test-Path -LiteralPath $configured -PathType Leaf)) {
        return $configured
    }
    $command = Get-Command Obsidian.exe -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        return $command.Source
    }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Obsidian\Obsidian.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Obsidian\Obsidian.exe"),
        (Join-Path $env:ProgramFiles "Obsidian\Obsidian.exe"),
        "$env:LOCALAPPDATA\Programs\Obsidian\Obsidian.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    $logPath = Join-Path $env:APPDATA "obsidian\obsidian.log"
    if (Test-Path -LiteralPath $logPath) {
        try {
            $log = Get-Content -LiteralPath $logPath -Raw -Encoding UTF8
            $match = [regex]::Match(
                $log,
                "Loaded main app package (.+?)\\resources\\obsidian\.asar"
            )
            if ($match.Success) {
                $candidate = Join-Path $match.Groups[1].Value "Obsidian.exe"
                if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                    return $candidate
                }
            }
        }
        catch {
        }
    }
    return ""
}

function Open-NoteUri {
    param([string]$RelativePath)
    if ([string]::IsNullOrWhiteSpace($RelativePath)) {
        return
    }
    $vaultLeaf = Split-Path -Leaf ([string]$script:Config.vault_path)
    $encodedVault = [Uri]::EscapeDataString($vaultLeaf)
    $segments = @($RelativePath -split "/" | ForEach-Object { [Uri]::EscapeDataString($_) })
    $encodedPath = $segments -join "/"
    $uri = "obsidian://open?vault={0}&file={1}" -f $encodedVault, $encodedPath
    $obsidianExe = Find-ObsidianExecutable
    if (-not [string]::IsNullOrWhiteSpace($obsidianExe)) {
        Start-Process -FilePath $obsidianExe -ArgumentList @($uri)
    }
    else {
        Start-Process $uri
    }
}

$script:HideTimer = New-Object System.Windows.Threading.DispatcherTimer
$script:HideTimer.Interval = [TimeSpan]::FromMilliseconds(1100)
$script:HideTimer.Add_Tick({
    $script:HideTimer.Stop()
    if (-not $script:Busy) {
        $window.Hide()
    }
})

function Finish-CaptureResult {
    param($Result)
    Set-Busy $false
    $script:CurrentJob = $null
    $script:LastResult = $Result
    $script:LastRelativePath = [string]$Result.relative_path
    $openButton.Visibility = [System.Windows.Visibility]::Visible
    if ([bool]$Result.duplicate) {
        Set-Status ("已存在相同内容：{0}" -f (Split-Path -Leaf $Result.path)) $script:BrushWarning
        $undoButton.Visibility = [System.Windows.Visibility]::Collapsed
    }
    else {
        Set-Status ("已归档到 {0}  ·  {1}" -f $Result.folder, (Split-Path -Leaf $Result.path)) $script:BrushSuccess
        $undoButton.Visibility = [System.Windows.Visibility]::Visible
    }
    $inputBox.Clear()
    if ([bool]$script:Config.open_obsidian_after_save) {
        try {
            Open-NoteUri $script:LastRelativePath
            $script:HideTimer.Stop()
            $script:HideTimer.Start()
        }
        catch {
            Write-AppLog "Open Obsidian failed: $($_.Exception.ToString())"
            Set-Status "笔记已保存，但打开 Obsidian 失败。可点击“打开笔记”重试。" $script:BrushWarning
        }
    }
}

function Finish-UndoResult {
    param($Result)
    Set-Busy $false
    $script:CurrentJob = $null
    $undoButton.Visibility = [System.Windows.Visibility]::Collapsed
    Set-Status ("已撤销，文件已移到恢复区：{0}" -f $Result.recovery) $script:BrushWarning
}

$timer = New-Object System.Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(250)
$timer.Add_Tick({
    if ($null -ne $script:ActivateEvent -and $script:ActivateEvent.WaitOne(0)) {
        Show-CaptureWindow
    }
    if ([string]::IsNullOrWhiteSpace($script:CurrentJob)) {
        return
    }
    $jobDir = $script:CurrentJob
    $progressPath = Join-Path $jobDir "progress.txt"
    $resultPath = Join-Path $jobDir "result.json"
    $errorPath = Join-Path $jobDir "error.txt"
    if (Test-Path -LiteralPath $progressPath) {
        try {
            $message = Get-Content -LiteralPath $progressPath -Raw -Encoding UTF8
            if (-not [string]::IsNullOrWhiteSpace($message)) {
                Set-Status $message.Trim()
            }
        }
        catch {
        }
    }
    if (Test-Path -LiteralPath $resultPath) {
        try {
            $raw = Get-Content -LiteralPath $resultPath -Raw -Encoding UTF8
            $result = $raw | ConvertFrom-Json
            $kind = $script:CurrentKind
            $script:CurrentJob = $null
            if ($kind -eq "undo") {
                Finish-UndoResult $result
            }
            else {
                Finish-CaptureResult $result
            }
        }
        catch {
            Set-Busy $false
            $script:CurrentJob = $null
            Set-Status "读取处理结果失败：$($_.Exception.Message)" $script:BrushError
        }
    }
    elseif (Test-Path -LiteralPath $errorPath) {
        try {
            $detail = Get-Content -LiteralPath $errorPath -Raw -Encoding UTF8
            $lines = @($detail -split "`r?`n" | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
            $message = $lines[-1]
            if ([string]::IsNullOrWhiteSpace($message)) {
                $message = "处理失败，请查看日志。"
            }
            Set-Busy $false
            $script:CurrentJob = $null
            Set-Status $message $script:BrushError
        }
        catch {
            Set-Busy $false
            $script:CurrentJob = $null
            Set-Status "处理失败，请查看日志。" $script:BrushError
        }
    }
})
$timer.Start()

function Show-Settings {
    $settingsXaml = @'
<Window
    xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
    Title="设置"
    Width="650"
    Height="470"
    ResizeMode="NoResize"
    WindowStartupLocation="CenterOwner"
    Background="#111318"
    FontFamily="Microsoft YaHei UI"
    Foreground="#f2f4f8">
  <Window.Resources>
    <Style TargetType="Button">
      <Setter Property="Foreground" Value="#f2f4f8"/>
      <Setter Property="Background" Value="#20242d"/>
      <Setter Property="BorderThickness" Value="0"/>
      <Setter Property="Padding" Value="14,8"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="FontSize" Value="12"/>
    </Style>
    <Style TargetType="TextBox">
      <Setter Property="Background" Value="#20242d"/>
      <Setter Property="Foreground" Value="#f2f4f8"/>
      <Setter Property="CaretBrush" Value="#f2f4f8"/>
      <Setter Property="BorderThickness" Value="0"/>
      <Setter Property="Padding" Value="10"/>
      <Setter Property="FontSize" Value="12"/>
    </Style>
    <Style TargetType="CheckBox">
      <Setter Property="Foreground" Value="#f2f4f8"/>
      <Setter Property="FontSize" Value="12"/>
      <Setter Property="Margin" Value="0,7"/>
    </Style>
  </Window.Resources>
  <Border Background="#191c23" CornerRadius="12" Padding="24" Margin="20">
    <Grid>
      <Grid.RowDefinitions>
        <RowDefinition Height="Auto"/>
        <RowDefinition Height="Auto"/>
        <RowDefinition Height="Auto"/>
        <RowDefinition Height="Auto"/>
        <RowDefinition Height="Auto"/>
        <RowDefinition Height="Auto"/>
        <RowDefinition Height="*"/>
        <RowDefinition Height="Auto"/>
      </Grid.RowDefinitions>
      <TextBlock Text="应用设置" FontSize="20" FontWeight="Bold" Margin="0,0,0,20"/>
      <StackPanel Grid.Row="1" Margin="0,0,0,15">
        <TextBlock Text="Obsidian 笔记库" FontWeight="Bold" Margin="0,0,0,7"/>
        <Grid>
          <Grid.ColumnDefinitions>
            <ColumnDefinition Width="*"/>
            <ColumnDefinition Width="Auto"/>
          </Grid.ColumnDefinitions>
          <TextBox x:Name="VaultPathBox"/>
          <Button x:Name="BrowseVaultButton" Grid.Column="1" Content="浏览" Margin="8,0,0,0"/>
        </Grid>
      </StackPanel>
      <StackPanel Grid.Row="2" Margin="0,0,0,10">
        <TextBlock Text="Ollama 模型" FontWeight="Bold" Margin="0,0,0,7"/>
        <ComboBox x:Name="ModelBox" FontSize="12" Padding="8"/>
      </StackPanel>
      <CheckBox x:Name="AutoPasteCheck" Grid.Row="3" Content="粘贴后自动开始整理"/>
      <CheckBox x:Name="OpenObsidianCheck" Grid.Row="4" Content="归档后自动打开 Obsidian 并定位笔记"/>
      <StackPanel Grid.Row="5" Margin="0,12,0,8">
        <TextBlock Text="全局唤起快捷键" FontWeight="Bold" Margin="0,0,0,7"/>
        <TextBox x:Name="HotkeyBox"/>
        <TextBlock
            Text="示例：Ctrl+Alt+V。必须包含 Ctrl/Alt/Shift/Win 之一；保存后会立即尝试注册。"
            Foreground="#a5adba"
            FontSize="11"
            Margin="0,6,0,0"/>
      </StackPanel>
      <TextBlock
          Grid.Row="6"
          Text="文件写入 AI-OS 现有分类；无法确定的内容进入 01_Inbox。"
          Foreground="#a5adba"
          FontSize="11"
          VerticalAlignment="Bottom"/>
      <Grid Grid.Row="7" Margin="0,18,0,0">
        <Grid.ColumnDefinitions>
          <ColumnDefinition Width="*"/>
          <ColumnDefinition Width="Auto"/>
          <ColumnDefinition Width="Auto"/>
        </Grid.ColumnDefinitions>
        <Button x:Name="OpenRecoveryButton" Content="打开恢复区"/>
        <Button x:Name="CancelSettingsButton" Grid.Column="1" Content="取消" Margin="8,0,0,0"/>
        <Button x:Name="SaveSettingsButton" Grid.Column="2" Content="保存设置" Background="#7c9cff" Foreground="#10131a" FontWeight="Bold" Margin="8,0,0,0"/>
      </Grid>
    </Grid>
  </Border>
</Window>
'@
    $dialog = [System.Windows.Markup.XamlReader]::Parse($settingsXaml)
    $dialog.Owner = $window
    $vaultPathBox = $dialog.FindName("VaultPathBox")
    $modelBox = $dialog.FindName("ModelBox")
    $hotkeyBox = $dialog.FindName("HotkeyBox")
    $autoPasteCheck = $dialog.FindName("AutoPasteCheck")
    $openObsidianCheck = $dialog.FindName("OpenObsidianCheck")
    $browseButton = $dialog.FindName("BrowseVaultButton")
    $cancelButton = $dialog.FindName("CancelSettingsButton")
    $saveButton = $dialog.FindName("SaveSettingsButton")
    $openRecoveryButton = $dialog.FindName("OpenRecoveryButton")

    $vaultPathBox.Text = [string]$script:Config.vault_path
    @("qwen2.5:7b-instruct", "qwen3.5:4b", "deepseek-r1:1.5b") | ForEach-Object {
        [void]$modelBox.Items.Add($_)
    }
    $modelBox.SelectedItem = [string]$script:Config.model
    if ($null -eq $modelBox.SelectedItem) {
        $modelBox.Text = [string]$script:Config.model
    }
    $hotkeyBox.Text = [string]$script:Config.hotkey
    $autoPasteCheck.IsChecked = [bool]$script:Config.auto_process_paste
    $openObsidianCheck.IsChecked = [bool]$script:Config.open_obsidian_after_save

    $browseButton.Add_Click({
        $browser = New-Object System.Windows.Forms.FolderBrowserDialog
        $browser.Description = "选择 Obsidian 笔记库"
        if (Test-Path -LiteralPath $vaultPathBox.Text) {
            $browser.SelectedPath = $vaultPathBox.Text
        }
        if ($browser.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
            $vaultPathBox.Text = $browser.SelectedPath
        }
    })
    $cancelButton.Add_Click({ $dialog.Close() })
    $openRecoveryButton.Add_Click({
        Start-Process explorer.exe -ArgumentList $script:RecoveryDir
    })
    $saveButton.Add_Click({
        $vaultPath = $vaultPathBox.Text.Trim()
        if (-not (Test-Path -LiteralPath (Join-Path $vaultPath ".obsidian") -PathType Container)) {
            [System.Windows.MessageBox]::Show("所选路径不是 Obsidian 笔记库。", "设置无效", "OK", "Warning") | Out-Null
            return
        }
        if (-not (Test-Path -LiteralPath (Join-Path $vaultPath "AI-OS") -PathType Container)) {
            [System.Windows.MessageBox]::Show("笔记库中缺少 AI-OS 文件夹。", "设置无效", "OK", "Warning") | Out-Null
            return
        }
        $model = [string]$modelBox.SelectedItem
        if ([string]::IsNullOrWhiteSpace($model)) {
            $model = $modelBox.Text.Trim()
        }
        if ([string]::IsNullOrWhiteSpace($model)) {
            [System.Windows.MessageBox]::Show("请选择 Ollama 模型。", "设置无效", "OK", "Warning") | Out-Null
            return
        }
        $hotkey = $hotkeyBox.Text.Trim()
        try {
            [void](Convert-HotkeyToBinding $hotkey)
        }
        catch {
            [System.Windows.MessageBox]::Show(
                $_.Exception.Message,
                "快捷键无效",
                "OK",
                "Warning"
            ) | Out-Null
            return
        }
        $script:Config.vault_path = $vaultPath
        $script:Config.model = $model
        $script:Config.hotkey = $hotkey
        $script:Config.auto_process_paste = [bool]$autoPasteCheck.IsChecked
        $script:Config.open_obsidian_after_save = [bool]$openObsidianCheck.IsChecked
        Save-Config
        [void](Register-CaptureHotkey $hotkey)
        Update-AutoModeLabel
        Set-Status "设置已保存。" $script:BrushSuccess
        $dialog.Close()
    })
    $dialog.ShowDialog() | Out-Null
}

$submitButton.Add_Click({ Submit-Text })
$chooseFilesButton.Add_Click({ Start-FileSelection })
$pasteButton.Add_Click({ Capture-Clipboard })
$settingsButton.Add_Click({ Show-Settings })
$openButton.Add_Click({
    try {
        Open-NoteUri $script:LastRelativePath
    }
    catch {
        Set-Status "无法打开 Obsidian。" $script:BrushError
    }
})
$undoButton.Add_Click({
    if ($null -eq $script:LastResult -or [bool]$script:LastResult.duplicate) {
        return
    }
    $answer = [System.Windows.MessageBox]::Show(
        "将把这条新笔记移出笔记库并放入恢复区。是否继续？",
        "撤销归档",
        "YesNo",
        "Question"
    )
    if ($answer -eq [System.Windows.MessageBoxResult]::Yes) {
        Start-Worker -Kind "undo" -UndoPath ([string]$script:LastResult.path)
    }
})
$exitButton.Add_Click({
    $script:AllowExit = $true
    $window.Close()
})
$inputBox.Add_PreviewKeyDown({
    if ($_.Key -eq [System.Windows.Input.Key]::V -and
        ([System.Windows.Input.Keyboard]::Modifiers -band [System.Windows.Input.ModifierKeys]::Control)) {
        $_.Handled = $true
        if ([bool]$script:Config.auto_process_paste) {
            Capture-Clipboard
        }
        else {
            $capture = Get-ClipboardCapture
            if ($null -ne $capture -and -not [string]::IsNullOrWhiteSpace($capture.Text)) {
                $inputBox.Text = $capture.Text
            }
        }
    }
    elseif ($_.Key -eq [System.Windows.Input.Key]::Enter -and
        ([System.Windows.Input.Keyboard]::Modifiers -band [System.Windows.Input.ModifierKeys]::Control)) {
        $_.Handled = $true
        Submit-Text
    }
})
$window.Add_Closing({
    param($sender, $eventArgs)
    if (-not $script:AllowExit) {
        $eventArgs.Cancel = $true
        $window.Hide()
    }
})
$window.Add_SourceInitialized({
    $helper = New-Object System.Windows.Interop.WindowInteropHelper($window)
    $script:HotkeyHandle = $helper.Handle
    [void](Register-CaptureHotkey ([string]$script:Config.hotkey))
    $script:HwndSource = [System.Windows.Interop.HwndSource]::FromHwnd($script:HotkeyHandle)
    $script:HwndSource.AddHook({
        param($hWnd, $message, $wParam, $lParam, [ref]$handled)
        if ($message -eq 0x0312 -and $wParam.ToInt32() -eq $script:HotkeyId) {
            Show-CaptureWindow
            $handled.Value = $true
        }
        return [IntPtr]::Zero
    })
})
$window.Add_Closed({
    if ($script:HotkeyHandle -ne [IntPtr]::Zero -and $script:HotkeyRegistered) {
        [void][NativeHotkey]::UnregisterHotKey($script:HotkeyHandle, $script:HotkeyId)
    }
    $timer.Stop()
    if ($null -ne $script:Mutex) {
        try {
            $script:Mutex.ReleaseMutex()
        }
        catch {
        }
        $script:Mutex.Dispose()
    }
    if ($null -ne $script:ActivateEvent) {
        $script:ActivateEvent.Dispose()
        $script:ActivateEvent = $null
    }
})

Update-AutoModeLabel
Write-AppLog "Application started"
if ($SelfTest) {
    $selfTestTimer = New-Object System.Windows.Threading.DispatcherTimer
    $selfTestTimer.Interval = [TimeSpan]::FromMilliseconds(1200)
    $selfTestTimer.Add_Tick({
        $selfTestTimer.Stop()
        $screenshotPath = [string]$env:OQC_SELF_TEST_SCREENSHOT
        if (-not [string]::IsNullOrWhiteSpace($screenshotPath)) {
            try {
                $bitmap = [System.Windows.Media.Imaging.RenderTargetBitmap]::new(
                    [int]$window.ActualWidth,
                    [int]$window.ActualHeight,
                    96,
                    96,
                    [System.Windows.Media.PixelFormats]::Pbgra32
                )
                $bitmap.Render($window)
                $encoder = New-Object System.Windows.Media.Imaging.PngBitmapEncoder
                $encoder.Frames.Add([System.Windows.Media.Imaging.BitmapFrame]::Create($bitmap))
                $stream = [System.IO.File]::Open(
                    $screenshotPath,
                    [System.IO.FileMode]::Create,
                    [System.IO.FileAccess]::Write
                )
                try {
                    $encoder.Save($stream)
                }
                finally {
                    $stream.Dispose()
                }
            }
            catch {
                Write-AppLog "Self-test screenshot failed: $($_.Exception.ToString())"
            }
        }
        $script:AllowExit = $true
        $window.Close()
    })
    $selfTestTimer.Start()
}
[void]$window.ShowDialog()
$timer.Stop()
