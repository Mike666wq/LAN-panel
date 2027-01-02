import assert from "node:assert/strict";
import {
  ApiError,
  checkAuth,
  clearAdminToken,
  fetchOverview,
  hasAdminToken,
  setAdminToken,
} from "../web/js/api.js";
import { renderAuthPrompt } from "../web/js/forms.js";

class FakeNode {}

function createFakeElement(tag) {
  const node = Object.assign(new FakeNode(), {
    tagName: String(tag).toUpperCase(),
    attributes: new Map(),
    listeners: new Map(),
    children: [],
    textContent: "",
    className: "",
    value: "",
    disabled: false,
    hidden: false,
    setAttribute(name, val) {
      const k = String(name);
      const v = String(val);
      this.attributes.set(k, v);
      if (k === "class") this.className = v;
      if (k === "type") this.type = v;
      if (k === "id") this.id = v;
      if (k === "role") this.role = v;
    },
    getAttribute(name) {
      return this.attributes.get(String(name)) ?? null;
    },
    addEventListener(type, fn) {
      const arr = this.listeners.get(type) || [];
      arr.push(fn);
      this.listeners.set(type, arr);
    },
    dispatchEvent(evt) {
      const arr = this.listeners.get(evt.type) || [];
      for (const fn of arr) fn(evt);
    },
    append(...items) {
      for (const item of items) {
        if (item == null || item === false) continue;
        this.children.push(typeof item === "string" ? { tagName: "#TEXT", textContent: item, children: [] } : item);
      }
    },
    appendChild(item) {
      this.append(item);
      return item;
    },
    get firstChild() {
      return this.children[0] ?? null;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) this.children.splice(idx, 1);
      return child;
    },
    focus() {},
  });
  return node;
}

function installFakeDom() {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevNode = globalThis.Node;
  globalThis.Node = FakeNode;
  globalThis.document = {
    createElement: (tag) => createFakeElement(tag),
    createTextNode: (text) => Object.assign(new FakeNode(), { tagName: "#TEXT", textContent: String(text), children: [] }),
  };
  globalThis.window = {
    setTimeout: (fn) => {
      // Avoid hanging timers in Node unit tests.
      void fn;
      return 0;
    },
  };
  return () => {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    globalThis.Node = prevNode;
  };
}

function findAll(root, predicate, out = []) {
  if (!root || typeof root !== "object") return out;
  if (predicate(root)) out.push(root);
  for (const child of root.children || []) {
    findAll(child, predicate, out);
  }
  return out;
}

function collectText(root) {
  if (!root) return "";
  if (root.tagName === "#TEXT") return root.textContent || "";
  return [root.textContent || "", ...(root.children || []).map(collectText)].join(" ");
}

async function runTests() {
  const restoreDom = installFakeDom();
  const prevLocation = globalThis.location;
  const prevFetch = globalThis.fetch;

  const setLoc = (loc) => {
    Object.defineProperty(globalThis, "location", {
      value: loc,
      configurable: true,
      writable: true,
    });
  };

  try {
    // 1. renderAuthPrompt blocks non-loopback non-private HTTP, hostnames, and missing location
    const untrustedLocations = [
      { protocol: "http:", hostname: "192.0.2.10" },
      { protocol: "http:", hostname: "8.8.8.8" },
      { protocol: "http:", hostname: "100.64.0.1" },
      { protocol: "http:", hostname: "169.254.1.1" },
      { protocol: "http:", hostname: "172.15.0.1" },
      { protocol: "http:", hostname: "172.32.0.1" },
      { protocol: "http:", hostname: "[fe80::1]" },
      { protocol: "http:", hostname: "panel.lan" },
      { protocol: "http:", hostname: "127.0.0.1.evil.test" },
      { protocol: "http:", hostname: "localhost.evil.test" },
      { protocol: "http:", hostname: "192.168.31.60.evil.test" },
      { protocol: "file:", hostname: "" },
      undefined,
    ];
    for (const loc of untrustedLocations) {
      const container = createFakeElement("div");
      let submitted = false;
      let cancelled = false;
      setLoc(loc);
      renderAuthPrompt(container, {
        onSubmit: () => { submitted = true; },
        onCancel: () => { cancelled = true; },
      });
      const forms = findAll(container, (n) => n.tagName === "FORM");
      const inputs = findAll(container, (n) => n.tagName === "INPUT");
      const submitBtns = findAll(container, (n) => n.tagName === "BUTTON" && n.getAttribute("type") === "submit");
      const alerts = findAll(container, (n) => n.getAttribute("role") === "alert");
      assert.equal(forms.length, 0, `expected no form for ${JSON.stringify(loc)}`);
      assert.equal(inputs.length, 0, `expected no input for ${JSON.stringify(loc)}`);
      assert.equal(submitBtns.length, 0, `expected no submit button for ${JSON.stringify(loc)}`);
      assert.equal(alerts.length, 1, `expected alert for ${JSON.stringify(loc)}`);
      assert.match(collectText(alerts[0]), /私有内网|HTTPS|协议/);
      assert.equal(submitted, false);

      const cancelBtns = findAll(container, (n) => n.tagName === "BUTTON" && n.getAttribute("type") === "button");
      assert.equal(cancelBtns.length, 1);
      cancelBtns[0].dispatchEvent({ type: "click" });
      assert.equal(cancelled, true);
    }

    // 2. renderAuthPrompt allows HTTPS, loopback HTTP, and strict private LAN IP HTTP, and re-checks on submit
    const trustedLocations = [
      { protocol: "https:", hostname: "192.0.2.10" },
      { protocol: "https:", hostname: "panel.example" },
      { protocol: "http:", hostname: "127.0.0.1" },
      { protocol: "http:", hostname: "localhost" },
      { protocol: "http:", hostname: "[::1]" },
      { protocol: "http:", hostname: "192.168.31.60" },
      { protocol: "http:", hostname: "10.0.0.10" },
      { protocol: "http:", hostname: "172.16.0.1" },
      { protocol: "http:", hostname: "172.31.255.254" },
      { protocol: "http:", hostname: "[fd00::60]" },
      { protocol: "http:", hostname: "[fc00::1]" },
    ];
    for (const loc of trustedLocations) {
      const container = createFakeElement("div");
      let gotToken = null;
      setLoc(loc);
      renderAuthPrompt(container, {
        onSubmit: (t) => { gotToken = t; },
      });
      const forms = findAll(container, (n) => n.tagName === "FORM");
      const inputs = findAll(container, (n) => n.tagName === "INPUT" && n.id === "admin-token-input");
      const submitBtns = findAll(container, (n) => n.tagName === "BUTTON" && n.getAttribute("type") === "submit");
      assert.equal(forms.length, 1, `expected form for ${JSON.stringify(loc)}`);
      assert.equal(inputs.length, 1, `expected token input for ${JSON.stringify(loc)}`);
      assert.equal(submitBtns.length, 1, `expected submit button for ${JSON.stringify(loc)}`);
      inputs[0].dispatchEvent({ type: "input", target: { value: "tok-123" } });
      forms[0].dispatchEvent({ type: "submit", preventDefault() {} });
      assert.equal(gotToken, "tok-123");
    }

    // Re-check inside submit handler if location becomes untrusted after render
    {
      const container = createFakeElement("div");
      let submitted = false;
      const loc = { protocol: "https:", hostname: "192.0.2.10" };
      renderAuthPrompt(container, {
        location: loc,
        onSubmit: () => { submitted = true; },
      });
      loc.protocol = "http:";
      const forms = findAll(container, (n) => n.tagName === "FORM");
      forms[0].dispatchEvent({ type: "submit", preventDefault() {} });
      assert.equal(submitted, false);
    }

    // 3. api.js blocks setting & sending admin token over non-private HTTP, preserves demo mode
    const fetchCalls = [];
    globalThis.fetch = async (url, init) => {
      fetchCalls.push({ url, init });
      const payload = url.startsWith("/api/overview")
        ? { mode: "demo", scenario: "dns", devices: [], links: [], paths: [], events: [] }
        : { ok: true };
      return {
        ok: true,
        status: 200,
        headers: new Map(),
        text: async () => JSON.stringify(payload),
      };
    };

    clearAdminToken();
    setLoc({ protocol: "http:", hostname: "192.0.2.10" });

    assert.throws(
      () => setAdminToken("synthetic-admin-token"),
      (err) => err instanceof ApiError && err.code === "insecure_transport" && /私有内网|HTTPS/.test(err.message),
    );
    assert.equal(hasAdminToken(), false);
    assert.equal(fetchCalls.length, 0);

    // Clearing token over untrusted HTTP must always succeed
    assert.doesNotThrow(() => setAdminToken(""));
    assert.doesNotThrow(() => clearAdminToken());

    // Demo / unauthenticated overview still works over non-private HTTP with no Authorization header
    const demoOv = await fetchOverview({ scenario: "dns" });
    assert.equal(demoOv.mode, "demo");
    assert.equal(fetchCalls.length, 1);
    assert.equal(fetchCalls[0].init.headers.Authorization, undefined);

    // Token set on private LAN HTTP succeeds
    fetchCalls.length = 0;
    setLoc({ protocol: "http:", hostname: "192.168.31.60" });
    setAdminToken("lan-http-token");
    assert.equal(hasAdminToken(), true);
    await checkAuth();
    assert.equal(fetchCalls.length, 1);
    assert.equal(fetchCalls[0].init.headers.Authorization, "Bearer lan-http-token");
    clearAdminToken();

    // Token set on HTTPS succeeds, then switching to non-private HTTP blocks fetch completely
    fetchCalls.length = 0;
    setLoc({ protocol: "https:", hostname: "192.0.2.10" });
    setAdminToken("synthetic-admin-token");
    assert.equal(hasAdminToken(), true);
    await checkAuth();
    assert.equal(fetchCalls.length, 1);
    assert.equal(fetchCalls[0].init.headers.Authorization, "Bearer synthetic-admin-token");

    fetchCalls.length = 0;
    setLoc({ protocol: "http:", hostname: "192.0.2.10" });
    await assert.rejects(
      () => checkAuth(),
      (err) => err instanceof ApiError && err.code === "insecure_transport" && /私有内网|HTTPS/.test(err.message),
    );
    await assert.rejects(
      () => fetchOverview(),
      (err) => err instanceof ApiError && err.code === "insecure_transport" && /私有内网|HTTPS/.test(err.message),
    );
    assert.equal(fetchCalls.length, 0, "fetch must not be called with token over plaintext non-private HTTP");

    // Loopback & IPv6 ULA HTTP still allow token login & API requests
    clearAdminToken();
    for (const loc of [
      { protocol: "http:", hostname: "127.0.0.1" },
      { protocol: "http:", hostname: "localhost" },
      { protocol: "http:", hostname: "[::1]" },
      { protocol: "http:", hostname: "[fd00::60]" },
    ]) {
      fetchCalls.length = 0;
      setLoc(loc);
      setAdminToken("loopback-token");
      await checkAuth();
      assert.equal(fetchCalls.length, 1);
      assert.equal(fetchCalls[0].init.headers.Authorization, "Bearer loopback-token");
      clearAdminToken();
    }

    console.log("test_admin_transport_frontend: ALL PASSED");
  } finally {
    clearAdminToken();
    globalThis.fetch = prevFetch;
    Object.defineProperty(globalThis, "location", {
      value: prevLocation,
      configurable: true,
      writable: true,
    });
    restoreDom();
  }
}

await runTests();
