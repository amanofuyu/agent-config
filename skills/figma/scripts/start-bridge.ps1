# 在当前可见的 Figma Design 文档中启动已导入的开发插件。使用 Windows PowerShell 5.1。
[CmdletBinding(DefaultParameterSetName='Check')]
param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9]+$')][string]$FileKey,
    [Parameter(ParameterSetName='Check')][switch]$Inspect,
    [Parameter(ParameterSetName='Finish')][ValidateRange(1,2147483647)][long]$MinimizeAgain
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

# 从系统类型库在内存中导入原生接口。托管 AutomationElement 默认可能激活窗口。
Add-Type -TypeDefinition @'
using System;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
public sealed class Uia : ITypeLibImporterNotifySink {
    [DllImport("oleaut32.dll", CharSet=CharSet.Unicode, PreserveSig=false)]
    static extern void LoadTypeLibEx(string path, int opt, out ITypeLib lib);
    public void ReportEvent(ImporterEventKind kind, int code, string msg) {
        if (kind == ImporterEventKind.ERROR_REFTOINVALIDTYPELIB) throw new InvalidOperationException(msg);
    }
    public Assembly ResolveRef(object arg) { throw new InvalidOperationException("意外的类型库引用"); }
    public static Assembly Types() {
        ITypeLib lib;
        LoadTypeLibEx(Environment.SystemDirectory+@"\UIAutomationCore.dll", 2, out lib);
        return new TypeLibConverter().ConvertTypeLibToAssembly(lib,"FigmaUia.dll",0,new Uia(),null,null,null,null);
    }
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out int id);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h,IntPtr after,int x,int y,int w,int height,int flags);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int how);
    public static void ResumeBehind(IntPtr h) {
        var fg = GetForegroundWindow();
        // HWND_BOTTOM，保留位置和尺寸，不激活，也不调整所有者窗口。
        var bottom = new IntPtr(1);
        const int flags = 0x200 | 0x10 | 0x02 | 0x01;
        if (!SetWindowPos(h,bottom,0,0,0,0,flags) || fg != GetForegroundWindow())
            throw new InvalidOperationException("无法将 Figma 安全置于后台");
        ShowWindow(h,4); // SW_SHOWNOACTIVATE
        if (!SetWindowPos(h,bottom,0,0,0,0,flags) || IsIconic(h))
            throw new InvalidOperationException("未能在后台还原 Figma");
    }
    public static int ForegroundProcess() {
        int id;
        GetWindowThreadProcessId(GetForegroundWindow(), out id);
        return id;
    }
}
'@
$lib = [Uia]::Types()
$ui = [FigmaUia.CUIAutomation8Class]::new()
$af = [FigmaUia.IUIAutomation2].GetProperty('AutoSetFocus')
$af.SetValue($ui,0,$null)
if ($af.GetValue($ui,$null) -ne 0) { throw '无法禁用 UI 自动聚焦' }

$elem = [FigmaUia.IUIAutomationElement]
$arr = [FigmaUia.IUIAutomationElementArray]
function Get-UiChildren($parent,[int]$kind,[string]$name) {
    # 30003 为 ControlType，30005 为 Name，4 为所有后代。
    $c = $ui.CreatePropertyCondition(30003,$kind)
    if ($name) {
        $c = [FigmaUia.IUIAutomation].GetMethod('CreateAndCondition').Invoke($ui,@($c,$ui.CreatePropertyCondition(30005,$name)))
    }
    $a = $elem.GetMethod('FindAll').Invoke($parent,@([FigmaUia.TreeScope]4,$c))
    $count = $arr.GetProperty('Length').GetValue($a,$null)
    for ($i=0; $i -lt $count; $i++) { $arr.GetMethod('GetElement').Invoke($a,@($i)) }
}
function Get-UiName($el) { $elem.GetProperty('CurrentName').GetValue($el,$null) }
function Get-UiPattern($el,[int]$id) { $elem.GetMethod('GetCurrentPattern').Invoke($el,@($id)) }
function Get-UiValue($el) {
    $obj = Get-UiPattern $el 10002
    if ($obj) { [FigmaUia.IUIAutomationValuePattern].GetProperty('CurrentValue').GetValue($obj,$null) }
}
function Test-Visible($el) {
    $elem.GetProperty('CurrentIsOffscreen').GetValue($el,$null) -eq 0
}
function Test-Target($el) {
    (Test-Visible $el) -and ((Get-UiValue $el) -cmatch "^https://www\.figma\.com/(?:design|file)/$FileKey(?:/|[?#]|$)")
}
function Assert-Background {
    if (-not (Test-Target $doc)) { throw '目标文档已改变，停止操作' }
    $front = [Uia]::ForegroundProcess()
    if (-not $front -or $front -in $apps.Id) { throw '无法确认 Figma 位于后台，停止操作' }
}
function Test-Bridge {
    @(Get-UiChildren $doc 50032 | Where-Object { (Get-UiName $_) -ceq 'Figma Desktop Bridge' }).Count -gt 0 -or
    @(Get-UiChildren $doc 50030 | Where-Object { (Get-UiName $_) -ceq 'Plugin: Figma Desktop Bridge' }).Count -gt 0
}
function Get-BridgeButton {
    Get-UiChildren $doc 50000 | Where-Object {
        (Get-UiName $_) -cmatch '^(plugins-menu-item icon )?Figma Desktop Bridge Development$' -and (Test-Visible $_)
    }
}
function Start-Bridge {
    # 只使用控件的 Toggle、Value 和 Invoke 操作。禁止模拟按键、点击或聚焦。
    $actions = @(Get-UiChildren $doc 50000 'Actions')
    if ($actions.Count -ne 1) { throw '未找到唯一的 Actions 按钮' }
    $toggle = Get-UiPattern $actions[0] 10015
    $tp = [FigmaUia.IUIAutomationTogglePattern]
    function Test-PanelClosed {
        [int]$tp.GetProperty('CurrentToggleState').GetValue($toggle,$null) -eq 0
    }
    if (-not (Test-PanelClosed)) { throw '操作面板已在使用，保留原状' }
    Assert-Background
    [void]$tp.GetMethod('Toggle').Invoke($toggle,$null)
    $invoked = $false
    try {
        for ($attempt=0; $attempt -lt 12; $attempt++) {
            Start-Sleep -Milliseconds 150
            Assert-Background
            $buttons = @(Get-BridgeButton)
            if ($buttons.Count) { break }
            $search = @(Get-UiChildren $doc 50004 | Where-Object { (Get-UiName $_) -ceq 'Search' -and (Test-Visible $_) })
            if ($search.Count) { break }
        }
        if (-not $buttons.Count) {
            if ($search.Count -ne 1 -or (Get-UiValue $search[0])) { throw '未找到唯一空白的插件搜索框' }
            $value = Get-UiPattern $search[0] 10002
            Assert-Background
            [void][FigmaUia.IUIAutomationValuePattern].GetMethod('SetValue').Invoke($value,@('Figma Desktop Bridge'))
            for ($attempt=0; $attempt -lt 15; $attempt++) {
                Start-Sleep -Milliseconds 200
                Assert-Background
                $buttons = @(Get-BridgeButton)
                if ($buttons.Count) { break }
            }
        }
        if ($buttons.Count -ne 1) { throw '未找到唯一的 Figma Desktop Bridge 开发插件' }
        $button = Get-UiPattern $buttons[0] 10000
        Assert-Background
        $invoked = $true
        [void][FigmaUia.IUIAutomationInvokePattern].GetMethod('Invoke').Invoke($button,$null)
    } finally {
        # 只收起本次打开、尚未执行命令的面板。
        if (-not $invoked) {
            Assert-Background
            if (-not (Test-PanelClosed)) { [void]$tp.GetMethod('Toggle').Invoke($toggle,$null) }
        }
    }
    for ($attempt=0; $attempt -lt 24; $attempt++) {
        Start-Sleep -Milliseconds 250
        Assert-Background
        if (Test-Bridge) { return 'started' }
    }
    throw '已发送启动请求，未确认插件窗口。请先核对 MCP 连接，勿重复启动'
}

function Restore-Minimized {
    Assert-Background
    if (-not [Uia]::IsIconic($hwnd)) {
        [void][Uia]::ShowWindow($hwnd,7) # SW_SHOWMINNOACTIVE
        if (-not [Uia]::IsIconic($hwnd)) { throw '未能还原最小化状态' }
    }
}

# 只认编辑器暴露的 URL，不按文件名猜测，也不切换标签页。
$apps = @(Get-Process -Name Figma -ErrorAction SilentlyContinue)
$docs = @(foreach ($app in $apps) {
    if ($app.MainWindowHandle -ne 0) {
        $root = $ui.ElementFromHandle($app.MainWindowHandle)
        Get-UiChildren $root 50030 | Where-Object { Test-Target $_ } | ForEach-Object {
            @{ doc=$_; hwnd=$app.MainWindowHandle }
        }
    }
})
if ($docs.Count -ne 1) { throw '未找到唯一可见的目标 Design 文档，未切换窗口或标签页' }
$doc = $docs[0].doc
$hwnd = $docs[0].hwnd
$result = @{fileKey=$FileKey; autoSetFocus=$false; minimizeAgain=$null}
if ($Inspect) {
    $result.state = if (Test-Bridge) { 'already_open' } else { 'closed' }
} elseif ($MinimizeAgain) {
    if ($MinimizeAgain -ne $hwnd.ToInt64()) { throw '目标窗口已更换，停止还原' }
    Restore-Minimized
    $result.state = 'minimized'
} else {
    Assert-Background
    $wasMinimized = [Uia]::IsIconic($hwnd)
    try {
        if ($wasMinimized) {
            [Uia]::ResumeBehind($hwnd)
            $result.minimizeAgain = $hwnd.ToInt64()
            Start-Sleep -Milliseconds 800
            Assert-Background
        }
        # 离线时 Figma 可能暂时不响应插件命令。只等待，不刷新或重开文件。
        for ($i=0; $i -lt 16; $i++) {
            $offline = @(Get-UiChildren $doc 50000 'Connection issue affecting saving. Click for details.')
            if (-not $offline.Count) { break }
            Start-Sleep -Milliseconds 300
            Assert-Background
        }
        if ($offline.Count) { throw 'Figma 仍提示保存连接异常，请等待文件重新连接' }
        $result.state = if (Test-Bridge) { 'already_open' } else { Start-Bridge }
        Assert-Background
    } catch {
        if ($wasMinimized -and -not [Uia]::IsIconic($hwnd)) { Restore-Minimized }
        throw
    }
}
$result.minimized = [Uia]::IsIconic($hwnd)
$result | ConvertTo-Json -Compress
