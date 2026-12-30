param(
    [string]$AppRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase

$AppRoot = $AppRoot.Trim().Trim('"', "'").TrimEnd('\', '/')
$ToolsDir = Join-Path $AppRoot '.tools'
$PyDir = Join-Path $ToolsDir 'psf-python'
$PyExe = Join-Path $PyDir 'python.exe'
$PywExe = Join-Path $PyDir 'pythonw.exe'
$StampFile = Join-Path $ToolsDir '.deps_ready_v1'
$LogsDir = Join-Path $AppRoot 'logs'
$InstallLog = Join-Path $LogsDir 'install.log'

if (-not (Test-Path $LogsDir)) {
    New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null
}

[xml]$xaml = @"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="LexiLens Setup"
        Width="490"
        SizeToContent="Height"
        WindowStartupLocation="CenterScreen"
        WindowStyle="None"
        AllowsTransparency="True"
        Background="Transparent"
        ResizeMode="NoResize"
        Topmost="True">
    <Border CornerRadius="16" Background="#161920" BorderBrush="#2E3442" BorderThickness="1" Padding="20">
        <StackPanel>
            <Grid x:Name="HeaderBar" Margin="0,0,0,14" Background="Transparent">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <Border Grid.Column="0" Width="36" Height="36" CornerRadius="10" Background="#1E3A5F" BorderBrush="#60A5FA" BorderThickness="1" Margin="0,0,12,0">
                    <TextBlock Text="LL" Foreground="#93C5FD" FontWeight="Bold" FontSize="14" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                </Border>
                <StackPanel Grid.Column="1" VerticalAlignment="Center">
                    <StackPanel Orientation="Horizontal">
                        <TextBlock Text="LexiLens Setup" Foreground="#F1F5F9" FontSize="15" FontWeight="SemiBold"/>
                        <Border CornerRadius="6" Background="#242936" Padding="6,1" Margin="8,0,0,0" VerticalAlignment="Center">
                            <TextBlock Text="v1.4.4" Foreground="#93C5FD" FontSize="11" FontFamily="Consolas"/>
                        </Border>
                    </StackPanel>
                    <TextBlock Text="Preparing your local Japanese companion" Foreground="#94A3B8" FontSize="12" Margin="0,2,0,0"/>
                </StackPanel>
                <Button x:Name="CloseBtn" Grid.Column="2" Content="X" Width="28" Height="28" Background="Transparent" Foreground="#94A3B8" BorderThickness="0" FontSize="12" Cursor="Hand" VerticalAlignment="Top"/>
            </Grid>

            <Grid Margin="0,0,0,8">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBlock x:Name="StatusText" Grid.Column="0" Text="Checking environment..." Foreground="#E2E8F0" FontSize="12.5" FontWeight="Medium"/>
                <TextBlock x:Name="PctText" Grid.Column="1" Text="5%" Foreground="#93C5FD" FontSize="12" FontFamily="Consolas"/>
            </Grid>

            <Border CornerRadius="5" Background="#242936" Height="8" Margin="0,0,0,12" ClipToBounds="True">
                <ProgressBar x:Name="SetupBar" Minimum="0" Maximum="100" Value="5" Height="8" Background="Transparent" Foreground="#60A5FA" BorderThickness="0"/>
            </Border>

            <StackPanel Margin="0,0,0,10">
                <Border CornerRadius="8" Background="#1E222B" BorderBrush="#2B303D" BorderThickness="1" Padding="10,6" Margin="0,0,0,5">
                    <Grid>
                        <TextBlock Text="1/3  Official PSF Python 3.12 runtime" Foreground="#CBD5E1" FontSize="12"/>
                        <TextBlock x:Name="Step1Badge" Text="Waiting" Foreground="#94A3B8" FontSize="11.5" FontFamily="Consolas" HorizontalAlignment="Right"/>
                    </Grid>
                </Border>
                <Border CornerRadius="8" Background="#1E222B" BorderBrush="#2B303D" BorderThickness="1" Padding="10,6" Margin="0,0,0,5">
                    <Grid>
                        <TextBlock Text="2/3  Pure-Python packages (no unsigned DLLs)" Foreground="#CBD5E1" FontSize="12"/>
                        <TextBlock x:Name="Step2Badge" Text="Waiting" Foreground="#94A3B8" FontSize="11.5" FontFamily="Consolas" HorizontalAlignment="Right"/>
                    </Grid>
                </Border>
                <Border CornerRadius="8" Background="#1E222B" BorderBrush="#2B303D" BorderThickness="1" Padding="10,6">
                    <Grid>
                        <TextBlock Text="3/3  Offline Japanese dictionary &amp; shortcut" Foreground="#CBD5E1" FontSize="12"/>
                        <TextBlock x:Name="Step3Badge" Text="Waiting" Foreground="#94A3B8" FontSize="11.5" FontFamily="Consolas" HorizontalAlignment="Right"/>
                    </Grid>
                </Border>
            </StackPanel>

            <Border x:Name="ErrorBox" Visibility="Collapsed" CornerRadius="10" Background="#2B161A" BorderBrush="#7F1D1D" BorderThickness="1" Padding="12" Margin="0,0,0,10">
                <StackPanel>
                    <TextBlock x:Name="ErrorTitle" Text="Setup paused" Foreground="#FCA5A5" FontSize="12.5" FontWeight="SemiBold"/>
                    <TextBlock x:Name="ErrorMsg" Text="" Foreground="#FECACA" FontSize="11.5" TextWrapping="Wrap" Margin="0,3,0,8"/>
                    <StackPanel Orientation="Horizontal">
                        <Button x:Name="RetryBtn" Content="Retry" Padding="14,5" Background="#EF4444" Foreground="#FFFFFF" BorderThickness="0" FontSize="12" Cursor="Hand" Margin="0,0,8,0"/>
                        <Button x:Name="OpenLogsBtn" Content="Open Logs" Padding="12,5" Background="#3B1D22" Foreground="#FECACA" BorderBrush="#7F1D1D" BorderThickness="1" FontSize="12" Cursor="Hand"/>
                    </StackPanel>
                </StackPanel>
            </Border>

            <ToggleButton x:Name="DetailsToggle" Content="Show Details (install.log)" Background="Transparent" Foreground="#93C5FD" BorderThickness="0" HorizontalAlignment="Left" FontSize="12" Cursor="Hand" Margin="0,0,0,6"/>
            <TextBox x:Name="LogBox" Visibility="Collapsed" IsReadOnly="True" Height="115" Background="#101218" Foreground="#94A3B8" BorderBrush="#2B303D" BorderThickness="1" FontFamily="Consolas" FontSize="11" TextWrapping="Wrap" VerticalScrollBarVisibility="Auto" Padding="8"/>

            <Border Margin="0,12,0,0" Padding="0,10,0,0" BorderBrush="#252A36" BorderThickness="0,1,0,0">
                <TextBlock Text="Microsoft/PSF-signed runtime only · 0% AI · Smart App Control safe" Foreground="#86EFAC" FontSize="11"/>
            </Border>
        </StackPanel>
    </Border>
</Window>
"@

$reader = New-Object System.Xml.XmlNodeReader $xaml
$window = [Windows.Markup.XamlReader]::Load($reader)

$HeaderBar = $window.FindName('HeaderBar')
$CloseBtn = $window.FindName('CloseBtn')
$StatusText = $window.FindName('StatusText')
$PctText = $window.FindName('PctText')
$SetupBar = $window.FindName('SetupBar')
$Step1Badge = $window.FindName('Step1Badge')
$Step2Badge = $window.FindName('Step2Badge')
$Step3Badge = $window.FindName('Step3Badge')
$ErrorBox = $window.FindName('ErrorBox')
$ErrorTitle = $window.FindName('ErrorTitle')
$ErrorMsg = $window.FindName('ErrorMsg')
$RetryBtn = $window.FindName('RetryBtn')
$OpenLogsBtn = $window.FindName('OpenLogsBtn')
$DetailsToggle = $window.FindName('DetailsToggle')
$LogBox = $window.FindName('LogBox')

$HeaderBar.Add_MouseLeftButtonDown({ $window.DragMove() })
$CloseBtn.Add_Click({ $window.Close() })
$DetailsToggle.Add_Checked({ $LogBox.Visibility = 'Visible'; $DetailsToggle.Content = 'Hide Details (install.log)' })
$DetailsToggle.Add_Unchecked({ $LogBox.Visibility = 'Collapsed'; $DetailsToggle.Content = 'Show Details (install.log)' })
$OpenLogsBtn.Add_Click({ Start-Process explorer.exe $LogsDir })

$state = [hashtable]::Synchronized(@{
    Pct = 5
    Status = 'Checking environment...'
    Step1 = 'Waiting'
    Step2 = 'Waiting'
    Step3 = 'Waiting'
    Done = $false
    Failed = $false
    ErrorText = ''
})

$workerScript = {
    param($AppRoot, $ToolsDir, $PyDir, $PyExe, $PywExe, $StampFile, $InstallLog, $State)
    function Write-Log([string]$msg) {
        $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $msg"
        Add-Content -LiteralPath $InstallLog -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
    }
    try {
        $env:WRAPT_DISABLE_EXTENSIONS = '1'
        Write-Log '=== LexiLens Visual Setup Started ==='
        if (-not (Test-Path $ToolsDir)) { New-Item -ItemType Directory -Path $ToolsDir -Force | Out-Null }

        # Step 1: Unblock & PSF Python 3.12.8
        $State.Step1 = 'Running'
        $State.Status = 'Downloading official PSF Python 3.12.8...'
        $State.Pct = 15
        try {
            Get-ChildItem -Path $AppRoot -Recurse -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue
        } catch {}

        # Remove legacy unsigned v1.0.1 artifacts if present
        foreach ($legacy in @((Join-Path $ToolsDir 'python'), (Join-Path $ToolsDir 'uv_cache'), (Join-Path $AppRoot '.venv'))) {
            if (Test-Path $legacy) { Remove-Item -Recurse -Force $legacy -ErrorAction SilentlyContinue }
        }
        $uvExe = Join-Path $ToolsDir 'uv.exe'
        if (Test-Path $uvExe) { Remove-Item -Force $uvExe -ErrorAction SilentlyContinue }

        if (-not (Test-Path $PyExe)) {
            if (-not (Test-Path $PyDir)) { New-Item -ItemType Directory -Path $PyDir -Force | Out-Null }
            $pyZip = Join-Path $ToolsDir 'python-3.12.8-embed-amd64.zip'
            $pyUrl = 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip'
            Write-Log "Downloading $pyUrl"
            Invoke-WebRequest -Uri $pyUrl -OutFile $pyZip -UseBasicParsing
            Unblock-File -Path $pyZip -ErrorAction SilentlyContinue
            Expand-Archive -Path $pyZip -DestinationPath $PyDir -Force
            Remove-Item -Force $pyZip -ErrorAction SilentlyContinue
        }
        if (-not (Test-Path $PyExe)) { throw 'Could not extract official PSF Python 3.12.8.' }

        $pthPath = Join-Path $PyDir 'python312._pth'
        Set-Content -LiteralPath $pthPath -Value "python312.zip`r`n.`r`n..\..`r`nLib\site-packages`r`nimport site`r`n" -Encoding Ascii
        $State.Step1 = 'Done'

        # Step 2: pip & pure-Python dependencies
        $State.Step2 = 'Running'
        $State.Status = 'Installing pure-Python packages...'
        $State.Pct = 48
        $pipDir = Join-Path $PyDir 'Lib\site-packages\pip'
        if (-not (Test-Path $pipDir)) {
            $getPip = Join-Path $ToolsDir 'get-pip.py'
            Write-Log 'Downloading get-pip.py'
            Invoke-WebRequest -Uri 'https://bootstrap.pypa.io/get-pip.py' -OutFile $getPip -UseBasicParsing
            & $PyExe $getPip --no-warn-script-location *>> $InstallLog
            Remove-Item -Force $getPip -ErrorAction SilentlyContinue
        }

        Write-Log 'Installing setuptools, wheel, and LexiLens pure-Python packages...'
        & $PyExe -m pip install --no-warn-script-location --upgrade setuptools wheel *>> $InstallLog
        $pkgs = @('starlette','uvicorn','wsproto','h11','anyio','sniffio','idna','click','python-multipart','mss','pynput','six','pykakasi','jaconv','deprecated','wrapt','puchikarui','chirptext','jamdict>=0.1a11.post2')
        & $PyExe -m pip install --no-build-isolation --no-warn-script-location --upgrade @pkgs *>> $InstallLog
        if ($LASTEXITCODE -ne 0) {
            Write-Log '[WARNING] Full dictionary install failed; retrying core packages...'
            $corePkgs = @('starlette','uvicorn','wsproto','h11','anyio','sniffio','idna','click','python-multipart','mss','pynput','six','pykakasi','jaconv','deprecated','wrapt')
            & $PyExe -m pip install --no-build-isolation --no-warn-script-location @corePkgs *>> $InstallLog
        }
        $State.Step2 = 'Done'

        # Step 3: Offline dictionary, strip unsigned third-party .pyd/.dll, create shortcut & stamp
        $State.Step3 = 'Running'
        $State.Status = 'Unpacking offline Japanese dictionary...'
        $State.Pct = 82
        try {
            & $PyExe -c "from nlp_analyzer import ensure_local_jamdict_db; ensure_local_jamdict_db()" *>> $InstallLog
        } catch {
            Write-Log "Dictionary unpack note: $($_.Exception.Message)"
        }

        $sitePkgs = Join-Path $PyDir 'Lib\site-packages'
        if (Test-Path $sitePkgs) {
            Get-ChildItem -Path $sitePkgs -Recurse -Include '*.pyd','*.dll' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
        }

        Set-Content -LiteralPath $StampFile -Value "v1.4.4 $(Get-Date -Format 's')" -Encoding UTF8

        # Create clean LexiLens.lnk shortcut pointing directly to windowless pythonw.exe
        try {
            $targetExe = if (Test-Path $PywExe) { $PywExe } else { $PyExe }
            $lnkPath = Join-Path $AppRoot 'LexiLens.lnk'
            $ws = New-Object -ComObject WScript.Shell
            $sc = $ws.CreateShortcut($lnkPath)
            $sc.TargetPath = $targetExe
            $sc.Arguments = "`"$(Join-Path $AppRoot 'desktop_app.py')`""
            $sc.WorkingDirectory = $AppRoot
            $sc.Description = 'LexiLens — Windowless Game Companion'
            $sc.Save()
            Write-Log "Created shortcut $lnkPath"
        } catch {
            Write-Log "Shortcut note: $($_.Exception.Message)"
        }

        Write-Log '=== Setup Complete ==='
        $State.Step3 = 'Done'
        $State.Pct = 100
        $State.Status = 'Ready! Launching LexiLens...'
        $State.Done = $true
    } catch {
        $State.Failed = $true
        $State.ErrorText = $_.Exception.Message
        $State.Status = 'Setup paused — error occurred'
        Write-Log "[ERROR] $($_.Exception.Message)"
    }
}

$script:psInstance = $null
function Start-SetupRun {
    $ErrorBox.Visibility = 'Collapsed'
    $state.Pct = 5
    $state.Status = 'Checking environment...'
    $state.Step1 = 'Waiting'
    $state.Step2 = 'Waiting'
    $state.Step3 = 'Waiting'
    $state.Done = $false
    $state.Failed = $false
    $state.ErrorText = ''
    $ps = [powershell]::Create()
    $null = $ps.AddScript($workerScript).AddArgument($AppRoot).AddArgument($ToolsDir).AddArgument($PyDir).AddArgument($PyExe).AddArgument($PywExe).AddArgument($StampFile).AddArgument($InstallLog).AddArgument($state)
    $script:psInstance = $ps
    $null = $ps.BeginInvoke()
}

$RetryBtn.Add_Click({ Start-SetupRun })

$timer = New-Object System.Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(250)
$timer.Add_Tick({
    $StatusText.Text = $state.Status
    $PctText.Text = "$($state.Pct)%"
    $SetupBar.Value = $state.Pct
    $Step1Badge.Text = $state.Step1
    $Step2Badge.Text = $state.Step2
    $Step3Badge.Text = $state.Step3

    foreach ($pair in @(@($Step1Badge, $state.Step1), @($Step2Badge, $state.Step2), @($Step3Badge, $state.Step3))) {
        $tb = $pair[0]; $val = $pair[1]
        if ($val -eq 'Done') { $tb.Foreground = '#4ADE80' }
        elseif ($val -eq 'Running') { $tb.Foreground = '#93C5FD' }
        elseif ($state.Failed -and $val -ne 'Done') { $tb.Foreground = '#F87171' }
        else { $tb.Foreground = '#94A3B8' }
    }

    if ($LogBox.Visibility -eq 'Visible' -and (Test-Path $InstallLog)) {
        try {
            $tail = Get-Content -LiteralPath $InstallLog -Tail 25 -ErrorAction SilentlyContinue
            if ($tail) {
                $LogBox.Text = ($tail -join "`r`n")
                $LogBox.ScrollToEnd()
            }
        } catch {}
    }

    if ($state.Failed) {
        $timer.Stop()
        $SetupBar.Foreground = '#EF4444'
        $ErrorTitle.Text = "Couldn't finish setup"
        $ErrorMsg.Text = "$($state.ErrorText)`r`nCheck logs\install.log for details, then click Retry."
        $ErrorBox.Visibility = 'Visible'
        if (-not $DetailsToggle.IsChecked) { $DetailsToggle.IsChecked = $true }
    } elseif ($state.Done) {
        $timer.Stop()
        $SetupBar.Foreground = '#4ADE80'
        $launchExe = if (Test-Path $PywExe) { $PywExe } else { $PyExe }
        Start-Process -FilePath $launchExe -ArgumentList "`"$(Join-Path $AppRoot 'desktop_app.py')`"" -WorkingDirectory $AppRoot
        $window.Close()
    }
})

$window.Add_ContentRendered({
    Start-SetupRun
    $timer.Start()
})

$null = $window.ShowDialog()
