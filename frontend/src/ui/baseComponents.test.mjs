import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const read = (name) => readFileSync(new URL(`./${name}`, import.meta.url), "utf8");
const button = read("Button.tsx");
const input = read("Input.tsx");
const select = read("Select.tsx");
const field = read("Field.tsx");
const card = read("Card.tsx");
const css = read("../index.css");

test("buttons use colour and spacing tokens", () => {
  assert.match(button, /bg-primary text-white hover:bg-primary-hover/);
  assert.match(button, /bg-danger text-white hover:bg-danger\/90/);
  assert.match(button, /rounded-control px-4 font-semibold/);
  assert.match(button, /h-8 px-3 text-xs/);
  assert.match(button, /px-6 text-body/);
  assert.doesNotMatch(button, /#[\da-fA-F]{3,8}/);
});

test("buttons stay keyboard-operable and expose busy state", () => {
  assert.match(button, /<button\s/);
  assert.match(button, /disabled=\{disabled \|\| loading\}/);
  assert.match(button, /aria-busy=\{loading \|\| undefined\}/);
  assert.match(button, /\{\.\.\.props\}/);
});

test("inputs and selects use the control radius and invalid-state tokens", () => {
  for (const source of [input, select]) {
    assert.match(source, /rounded-control/);
    assert.doesNotMatch(source, /rounded-card/);
    assert.match(source, /aria-\[invalid=true\]:border-danger/);
    assert.match(source, /aria-\[invalid=true\]:ring-2/);
    assert.match(source, /disabled:cursor-not-allowed/);
    assert.doesNotMatch(source, /#[\da-fA-F]{3,8}/);
  }
});

test("fields link labels, errors and helpers to their controls", () => {
  assert.match(field, /htmlFor=\{id\}/);
  assert.match(field, /"aria-invalid": error \? true/);
  assert.match(field, /"aria-describedby": error \|\| helper \? descriptionId/);
  assert.match(field, /role="alert"/);
});

test("cards use surface, border, radius, shadow and grid spacing tokens", () => {
  assert.match(card, /rounded-card border border-border bg-surface p-6 shadow-card/);
  assert.doesNotMatch(card, /#[\da-fA-F]{3,8}/);
});

test("focus ring and control type sizes stay token-based", () => {
  assert.match(css, /\*:focus-visible \{\n\s+outline: 2px solid var\(--color-primary\)/);
  assert.match(css, /font-size: var\(--text-body\);/);
  assert.match(css, /font-size: var\(--text-base\);/);
  assert.doesNotMatch(css, /font-size: 1[46]px;/);
});
