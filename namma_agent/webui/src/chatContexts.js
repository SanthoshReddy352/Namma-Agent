import { createContext } from "react";

// Chat views provide `send(text)` so a secret card can tell the agent "saved".
// Kept in its own tiny module so the chat shell does not pull SetupUI (and the
// rest of the setup wizard) into the core bundle (Phase 6).
export const ChatSendContext = createContext(null);

// Phase 12: question cards read their answered / graded state from the chat
// ({questions: {id: {status, attempt}}, graded: {id: {correct, …}}}).
// Phase 15.1: the chat's mode switch, so a "Switch to Setup mode" card can flip
// the composer to Setup and resend the message there.
export const ChatModeContext = createContext(null);

export const QuestionStateContext = createContext({ questions: {}, graded: {} });
