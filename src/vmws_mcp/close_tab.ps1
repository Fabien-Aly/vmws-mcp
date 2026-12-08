# Ferme l'onglet d'une VM eteinte dans VMware Workstation, sans souris ni clavier :
# trouve l'onglet par UI Automation puis envoie un clic (PostMessage) sur sa croix.
# Code de sortie : 0 = onglet ferme ou absent, 1 = toujours ouvert, 2 = Workstation introuvable.
param([Parameter(Mandatory = $true)][string]$Name)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class VmwsTab {
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
}
"@
$A = [System.Windows.Automation.AutomationElement]
$Scope = [System.Windows.Automation.TreeScope]
$p = Get-Process vmware -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
if (-not $p) { exit 2 }
$w = $A::FromHandle($p.MainWindowHandle)
$strip = $w.FindFirst($Scope::Descendants,
  (New-Object System.Windows.Automation.PropertyCondition($A::ClassNameProperty, "vmware.TabStrip")))
if (-not $strip) { exit 2 }
$byName = New-Object System.Windows.Automation.PropertyCondition($A::NameProperty, $Name)
$tab = $strip.FindFirst($Scope::Children, $byName)
if (-not $tab) { exit 0 }
$h = [IntPtr]$tab.Current.NativeWindowHandle
$r = $tab.Current.BoundingRectangle
# Croix de fermeture : a droite de l'onglet, un peu sous le milieu (vu sur Workstation 26).
$x = [int]$r.Width - 18
$y = [int]($r.Height * 0.6)
$l = [IntPtr](($y -shl 16) -bor $x)
[VmwsTab]::PostMessage($h, 0x200, [IntPtr]0, $l) | Out-Null   # survol
Start-Sleep -Milliseconds 150
[VmwsTab]::PostMessage($h, 0x201, [IntPtr]1, $l) | Out-Null   # bouton gauche enfonce
Start-Sleep -Milliseconds 80
[VmwsTab]::PostMessage($h, 0x202, [IntPtr]0, $l) | Out-Null   # bouton gauche relache
for ($i = 0; $i -lt 20; $i++) {
  Start-Sleep -Milliseconds 250
  if (-not $strip.FindFirst($Scope::Children, $byName)) { exit 0 }
}
exit 1
