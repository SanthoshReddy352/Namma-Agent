// Settings nav icons: Tabler, one per section, drawn in currentColor
// (Phase 9 W1 — replaces the hand-drawn path table).
import {
  IconActivity, IconAdjustmentsHorizontal, IconBell, IconBellRinging, IconBrain, IconCalendarRepeat, IconChartLine,
  IconCpu, IconCurrencyRupee, IconDevices, IconEye, IconFlask, IconGavel, IconHistory, IconLock, IconInfoCircle, IconMessages, IconPackage, IconPalette,
  IconPlug, IconPlugConnected, IconPointer, IconShieldCheck, IconSparkles, IconTimeline, IconTool, IconUserCircle, IconWorld,
} from "@tabler/icons-react";

export const TAB_ICONS = {
  Behavior: IconAdjustmentsHorizontal,
  Persona: IconUserCircle,
  Appearance: IconPalette,
  Notifications: IconBell,
  Proactivity: IconBellRinging,
  Model: IconCpu,
  Skills: IconSparkles,
  Toolsets: IconTool,
  MCP: IconPlug,
  Connectors: IconPlugConnected,
  Packs: IconPackage,
  Browser: IconWorld,
  Doom: IconPointer,
  Messaging: IconMessages,
  Devices: IconDevices,
  Memory: IconBrain,
  Security: IconShieldCheck,
  Rules: IconGavel,
  Vault: IconLock,
  Spending: IconCurrencyRupee,
  Checkpoints: IconHistory,
  Learning: IconChartLine,
  Routines: IconCalendarRepeat,
  Watchers: IconEye,
  Activity: IconTimeline,
  Lab: IconFlask,
  Status: IconActivity,
  About: IconInfoCircle,
};

export function TabIcon({ name }) {
  const Icon = TAB_ICONS[name];
  return Icon ? <Icon size={16} stroke={1.7} className="shrink-0" aria-hidden="true" /> : null;
}
