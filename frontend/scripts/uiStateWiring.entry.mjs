// Source for the generated page-render tests. Real page components are rendered
// with a stubbed query layer so pending, failed and empty states are deterministic.
import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import MembersPage from "../src/pages/MembersPage";
import LoansPage, { NewLoanApplicationPage } from "../src/pages/LoansPage";

const roles = ["officer", "committee", "treasurer", "admin", "auditor"];
const session = { user_id: "u1", email: "ada@example.test", full_name: "Ada", roles };

function renderPage(Page, path, config) {
  config.data = { session, ...config.data };
  globalThis.__UI_STATE__ = config;
  globalThis.__UI_STATE_BUTTONS__ = [];
  const html = renderToStaticMarkup(
    React.createElement(
      MemoryRouter,
      { initialEntries: [path] },
      React.createElement(
        Routes,
        null,
        React.createElement(Route, { path, element: React.createElement(Page) }),
      ),
    ),
  );
  return { html, buttons: globalThis.__UI_STATE_BUTTONS__ };
}

function retryHandler(buttons) {
  const retry = buttons.find((button) => /Try again/.test(button.text));
  assert.ok(retry, "a Try again button was rendered");
  return retry.onClick;
}

function stateTests(name, Page, path, key, { loading, empty, error }, data = {}) {
  test(`${name} renders loading text while its fetch is pending`, () => {
    const { html } = renderPage(Page, path, { data: { ...data }, pendingKeys: [key] });
    assert.match(html, loading);
  });

  test(`${name} renders an error and retry button when the fetch fails`, () => {
    const { html, buttons } = renderPage(Page, path, { data: { ...data }, errorKeys: [key] });
    assert.match(html, error);
    assert.match(html, /Try again/);
    assert.equal(typeof retryHandler(buttons), "function");
  });

  test(`${name} retry calls the same fetch again`, () => {
    const state = { data: { ...data }, errorKeys: [key], refetches: 0 };
    const { buttons } = renderPage(Page, path, state);
    retryHandler(buttons)();
    assert.equal(state.refetches, 1);
  });

  test(`${name} renders its empty message for an empty result`, () => {
    const { html } = renderPage(Page, path, { data: { ...data } });
    assert.match(html, empty);
  });
}

stateTests(
  "Members",
  MembersPage,
  "/members",
  "members",
  {
    loading: /Loading/i,
    empty: /No members found/,
    error: /Members could not be loaded/,
  },
  { members: [] },
);

stateTests("Loans", LoansPage, "/loans", "loan-applications", {
  loading: /Loading/i,
  empty: /No loan applications found/,
  error: /Loans could not be loaded/,
});

stateTests(
  "New loan application",
  NewLoanApplicationPage,
  "/loans/new",
  "members",
  {
    loading: /Loading members/,
    empty: /No members found/,
    error: /Members could not be loaded/,
  },
  { members: [], "loan-products": [] },
);
