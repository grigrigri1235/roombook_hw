// Shared client for the core page and plugin pages: <script src="/static/roombook.js"></script>
// rb.token(): the saved token (localStorage "roombook_token") or null.
// rb.api(method, path, body): fetch with the token, returns the parsed JSON;
// throws Error("<message> (<code>)") on an error answer.
"use strict";

const rb = {
  token: () => localStorage.getItem("roombook_token"),

  async api(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    const token = rb.token();
    if (token) headers.Authorization = "Bearer " + token;
    const resp = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
    const data = await resp.json().catch(() => null);
    if (!resp.ok) {
      const err = data && data.error ? data.error : { code: "http_" + resp.status, message: resp.statusText };
      throw new Error(err.message + " (" + err.code + ")");
    }
    return data;
  },
};
