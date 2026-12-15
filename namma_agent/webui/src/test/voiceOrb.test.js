import { describe, expect, it } from "vitest";
import { addCaption, coinState, endCaption, floatToPcm16, pcm16ToFloat, realtimeURL, rms, silenceGate } from "../voiceOrb.js";

describe("voice orb — coin states", () => {
  it("maps the phase and the agent turn to listening / thinking / acting / speaking", () => {
    expect(coinState("listening")).toBe("listening");
    expect(coinState("transcribing")).toBe("thinking");
    expect(coinState("working", { status: "thinking", tools: [] })).toBe("thinking");
    expect(coinState("working", { status: "thinking", tools: ["web_search"] })).toBe("acting");
    expect(coinState("working", { status: "streaming", tools: ["web_search"] })).toBe("thinking");
    expect(coinState("working", { status: "thinking", tools: [], approval: true })).toBe("waiting");
    expect(coinState("speaking")).toBe("speaking");
    expect(coinState("idle")).toBe("idle");
  });
});

describe("voice orb — end of speech", () => {
  it("stops after you speak and then go quiet", () => {
    const g = silenceGate({ threshold: 0.02, hangMs: 1000, noSpeechMs: 5000 });
    expect(g.push(0.001, 0)).toBe("continue");
    expect(g.push(0.1, 300)).toBe("continue");
    expect(g.push(0.005, 900)).toBe("continue");
    expect(g.push(0.005, 1301)).toBe("stop");
  });
  it("gives up when nothing is said", () => {
    const g = silenceGate({ noSpeechMs: 3000 });
    expect(g.push(0, 0)).toBe("continue");
    expect(g.push(0, 3000)).toBe("cancel");
    expect(g.spoke).toBe(false);
  });
  it("doesn't take a click for speech", () => {
    const g = silenceGate({ hangMs: 1000, noSpeechMs: 3000 });
    g.push(0.001, 0);
    expect(g.push(0.3, 85)).toBe("continue");      // one 85 ms frame: a click
    expect(g.push(0.001, 170)).toBe("continue");
    expect(g.push(0.001, 1500)).toBe("continue");  // no "stop" — nothing was said yet
    expect(g.spoke).toBe(false);
    expect(g.push(0.001, 3000)).toBe("cancel");
  });
  it("hears speech over a noisy room but not the room itself", () => {
    const g = silenceGate({ hangMs: 1000, noSpeechMs: 3000 });
    let t = 0;
    for (; t <= 1000; t += 85) expect(g.push(0.03, t)).toBe("continue");   // fan hiss above 0.02
    expect(g.spoke).toBe(false);
    for (; t <= 1600; t += 85) g.push(0.2, t);                              // then a question
    expect(g.spoke).toBe(true);
    let r = "continue";
    for (; r === "continue" && t < 4000; t += 85) r = g.push(0.03, t);
    expect(r).toBe("stop");
  });
  it("caps a long question", () => {
    const g = silenceGate({ maxMs: 2000, hangMs: 5000 });
    g.push(0.5, 0);
    expect(g.push(0.5, 2000)).toBe("stop");
  });
});

describe("voice orb — audio helpers", () => {
  it("converts float and PCM16 both ways and measures level", () => {
    const pcm = floatToPcm16(new Float32Array([0, 1, -1, 0.5, 2]));
    expect(Array.from(pcm)).toEqual([0, 32767, -32768, 16383, 32767]);
    const back = pcm16ToFloat(pcm);
    expect(back[2]).toBe(-1);
    expect(rms(new Float32Array([0.5, -0.5]))).toBeCloseTo(0.5);
    expect(rms(new Float32Array([]))).toBe(0);
  });
  it("builds the realtime socket URL beside /ws", () => {
    expect(realtimeURL({ protocol: "http:", host: "127.0.0.1:8000" })).toBe("ws://127.0.0.1:8000/ws/realtime");
    expect(realtimeURL({ protocol: "https:", host: "a.b" }, "t k")).toBe("wss://a.b/ws/realtime?token=t%20k");
  });
  it("joins streamed transcript pieces into captions", () => {
    let c = addCaption([], "you", "what's");
    c = addCaption(c, "you", "the time");
    expect(c).toEqual([{ who: "you", text: "what's the time", done: false }]);
    c = endCaption(c);
    c = addCaption(c, "agent", "It's nine.");
    expect(c.map((l) => l.who)).toEqual(["you", "agent"]);
  });
});
