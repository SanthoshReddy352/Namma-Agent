// Phase 22.4: the persona coin, animated by what the assistant is doing:
// listening (a ring that breathes with your voice), thinking (a turning arc),
// acting (orbiting sparks), speaking (ripples), waiting (a steady amber ring).
import Logo from "./Logo.jsx";

export default function VoiceCoin({ state = "idle", level = 0, size = 96, label = "" }) {
  const lv = Math.min(1, Math.max(0, level * 8));
  return (
    <div className={`voice-coin voice-coin--${state}`} style={{ width: size, height: size, "--lv": lv }}
         role="img" aria-label={label || state}>
      <span className="voice-coin-ring" aria-hidden="true" />
      <span className="voice-coin-arc" aria-hidden="true" />
      <span className="voice-coin-sparks" aria-hidden="true"><i /><i /><i /></span>
      <span className="voice-coin-ripple" aria-hidden="true" />
      <Logo variant="medallion" solid size={size} />
    </div>
  );
}
