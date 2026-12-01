// Test-only Button stand-in: records click handlers so retry wiring can be exercised
// without a DOM. The real page and shared state components are still rendered.
import React from "react";

export function Button({ children, onClick, ...props }) {
  (globalThis.__UI_STATE_BUTTONS__ ??= []).push({
    text: typeof children === "string" ? children : "",
    onClick,
    variant: props.variant,
  });
  return React.createElement("button", { type: "button" }, children);
}
