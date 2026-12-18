# Phase 26.5: check that namma_agent/core/uia_native.cs declares each UI Automation method at the
# same vtable slot as UIAutomationCore.dll's own type library says. Run after editing that file:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/doom_spike/check_uia_slots.ps1
# Prints each checked method and exits 1 on any mismatch.
$ErrorActionPreference = 'Stop'
$src = Join-Path $PSScriptRoot '..\..\namma_agent\core\uia_native.cs'
Add-Type -Path $src -ReferencedAssemblies 'System.Web.Extensions'
Add-Type -TypeDefinition @'
using System; using System.Reflection; using System.Runtime.InteropServices;
public class NammaTlbCheck : ITypeLibImporterNotifySink {
  [DllImport("oleaut32.dll", CharSet=CharSet.Unicode, PreserveSig=false)]
  static extern void LoadTypeLibEx(string f, int kind, [MarshalAs(UnmanagedType.Interface)] out object tl);
  public void ReportEvent(ImporterEventKind k, int c, string m) {}
  public Assembly ResolveRef(object t) { return null; }
  public static Assembly Load() {
    object tl; LoadTypeLibEx("UIAutomationCore.dll", 2, out tl);
    return new TypeLibConverter().ConvertTypeLibToAssembly(tl, "NammaTlbCheck.dll", TypeLibImporterFlags.None,
      new NammaTlbCheck(), null, null, "Tlb", null);
  }
}
'@
$tlb = [NammaTlbCheck]::Load()
$map = @{ IUia = 'IUIAutomation'; IUia2 = 'IUIAutomation2'; IUiaElement = 'IUIAutomationElement';
          IUiaCacheRequest = 'IUIAutomationCacheRequest'; IUiaElementArray = 'IUIAutomationElementArray';
          IUiaTreeWalker = 'IUIAutomationTreeWalker'; IUiaInvoke = 'IUIAutomationInvokePattern';
          IUiaValue = 'IUIAutomationValuePattern'; IUiaToggle = 'IUIAutomationTogglePattern';
          IUiaExpandCollapse = 'IUIAutomationExpandCollapsePattern'; IUiaSelectionItem = 'IUIAutomationSelectionItemPattern';
          IUiaLegacy = 'IUIAutomationLegacyIAccessiblePattern'; IUiaScroll = 'IUIAutomationScrollPattern';
          IUiaScrollItem = 'IUIAutomationScrollItemPattern'; IUiaCondition = 'IUIAutomationCondition' }
$bad = 0; $checked = 0
foreach ($ours in $map.Keys) {
  $mine = [Type]"NammaUia.$ours"; $real = $tlb.GetType("Tlb.$($map[$ours])")
  if ($mine.GUID -ne $real.GUID) { "GUID MISMATCH $ours"; $bad++ }
  $slots = @{}; foreach ($m in $real.GetMethods()) { $slots[$m.Name] = [Runtime.InteropServices.Marshal]::GetComSlotForMethodInfo($m) }
  foreach ($m in $mine.GetMethods()) {
    if ($m.Name -match '^_\d\d$') { continue }
    $s = [Runtime.InteropServices.Marshal]::GetComSlotForMethodInfo($m)
    $want = $slots[$m.Name]
    $checked++
    if ($want -ne $s) { "MISMATCH $ours.$($m.Name): ours $s, type library $want"; $bad++ } else { "ok $ours.$($m.Name) $s" }
  }
}
"checked $checked methods, $bad problems"
if ($bad) { exit 1 }
