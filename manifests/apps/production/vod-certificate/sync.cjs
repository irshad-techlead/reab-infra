"use strict";
const fs = require("node:fs");
const crypto = require("node:crypto");
const https = require("node:https");
const assert = require("node:assert/strict");
const tls = require("node:tls");
const SpaceName = "reab-vod-space";
const hosts = [
  ["vod.reab.com", "vod_play", "PlayInstanceInfo"],
  ["reab-vod-space-images.reab.com", "vod_image", "ImageInstanceInfo"],
];

function inspect(certificate, privateKey) {
  const leaf = new crypto.X509Certificate(certificate);
  assert(
    leaf.checkPrivateKey(crypto.createPrivateKey(privateKey)),
    "key mismatch",
  );
  assert(!leaf.ca && Date.parse(leaf.validFrom) <= Date.now());
  assert(Date.parse(leaf.validTo) > Date.now() + 7 * 86400000);
  const names = hosts.map(([name]) => "DNS:" + name).sort();
  assert.deepEqual(leaf.subjectAltName.split(", ").sort(), names);
  assert(certificate.match(/BEGIN CERTIFICATE/g)?.length >= 2, "missing chain");
  return leaf;
}

function binding(info, [domain, , section]) {
  const rows =
    info[section]?.ByteInstances?.flatMap((x) => x.Domains ?? []) ?? [];
  const matches = rows.filter((x) => x.Domain === domain);
  assert.equal(matches.length, 1, "unexpected domain mapping");
  const entry = matches[0];
  assert.equal(entry.Status, "enable");
  assert.equal(entry.ConfigStatus, "enable");
  assert.equal(entry.Certificate?.HttpsStatus, "enable");
  assert(Number.isFinite(Date.parse(entry.Certificate.ExpiredAt)));
  return entry.Certificate;
}

function edge(domain, fingerprint) {
  return new Promise((resolve, reject) => {
    const socket = tls.connect(
      { host: domain, port: 443, servername: domain },
      () => {
        const same = socket.getPeerCertificate().fingerprint256 === fingerprint;
        socket.end();
        if (same) resolve();
        else reject(new Error("edge deployment pending"));
      },
    );
    socket.setTimeout(12000, () => socket.destroy(new Error("TLS timeout")));
    socket.on("error", reject);
  });
}

function stateClient() {
  const serviceAccount = "/var/run/secrets/kubernetes.io/serviceaccount/";
  const token = fs.readFileSync(serviceAccount + "token", "utf8");
  const ca = fs.readFileSync(serviceAccount + "ca.crt");
  const endpoint =
    "/api/v1/namespaces/production/configmaps/vod-certificate-state";
  function request(method, body) {
    return new Promise((resolve, reject) => {
      const payload = body ? JSON.stringify(body) : undefined;
      const req = https.request(
        {
          hostname: "kubernetes.default.svc",
          port: 443,
          path: endpoint,
          method,
          ca,
          headers: {
            authorization: "Bearer " + token,
            ...(payload
              ? { "content-type": "application/merge-patch+json" }
              : {}),
          },
        },
        (response) => {
          let size = 0,
            chunks = [];
          response.on("data", (chunk) => {
            size += chunk.length;
            if (size > 1048576)
              req.destroy(new Error("State response too large"));
            else chunks.push(chunk);
          });
          response.on("end", () => {
            if (response.statusCode < 200 || response.statusCode >= 300)
              return reject(new Error("State request failed"));
            try {
              resolve(JSON.parse(Buffer.concat(chunks).toString()));
            } catch {
              reject(new Error("Invalid state response"));
            }
          });
        },
      );
      req.setTimeout(10000, () =>
        req.destroy(new Error("State request timeout")),
      );
      req.on("error", reject);
      req.end(payload);
    });
  }
  return {
    readState: async () => (await request("GET")).data ?? {},
    writeState: (state) => request("PATCH", { data: state }),
  };
}

async function sync({ api, state, certificate, privateKey, verify = edge }) {
  const leaf = inspect(certificate, privateKey);
  const fingerprint = leaf.fingerprint256;
  const list = () => api("ListDomain", { SpaceName });
  const initial = await list();
  const existing = hosts.map((h) => binding(initial, h));
  let saved = await state.readState();
  if (
    saved.fingerprint !== fingerprint ||
    !/^cert-[a-zA-Z0-9-]+$/.test(saved.certificateId || "")
  ) {
    assert(
      existing.every((c) => Date.parse(c.ExpiredAt) < Date.parse(leaf.validTo)),
      "would shorten validity",
    );
    const uploaded = await api(
      "AddCertificate",
      {},
      {
        CertName: "reab-vod-" + leaf.serialNumber.slice(-12),
        Desc: "REAB VOD automatic renewal",
        Source: "cert_center",
        Certificate: certificate,
        PrivateKey: privateKey,
      },
      "cdn",
      "cdn.byteplusapi.com",
      "2021-03-01",
    );
    assert(/^cert-[a-zA-Z0-9-]+$/.test(uploaded.CertId));
    saved = {
      fingerprint,
      certificateId: uploaded.CertId,
      expiresAt: leaf.validTo,
    };
    await state.writeState(saved);
  }
  const CertId = saved.certificateId;
  for (const h of hosts) {
    const [Domain, DomainType] = h;
    const current = binding(await list(), h);
    if (current.CertificateCenterCertificateId === CertId) continue;
    assert(
      Date.parse(current.ExpiredAt) < Date.parse(leaf.validTo),
      "would replace newer certificate",
    );
    await api(
      "UpdateVodDomainConfig",
      {},
      {
        SpaceName,
        DomainType,
        UpdateCdnConfigParam: {
          Domain,
          HTTPS: { Switch: true, HTTP2: true, CertInfo: { CertId } },
        },
      },
      "vod",
      "vod.byteplusapi.com",
      "2026-08-01",
    );
    console.log("Updated", Domain);
  }
  for (let i = 0; i < 24; i++) {
    try {
      const info = await list();
      for (const h of hosts) {
        assert.equal(binding(info, h).CertificateCenterCertificateId, CertId);
        await verify(h[0], fingerprint);
      }
      return console.log(
        "Verified both VOD certificates through",
        leaf.validTo,
      );
    } catch (err) {
      if (i === 23) throw err;
      await new Promise((resolve) => setTimeout(resolve, 10000));
    }
  }
}

async function main() {
  const { sign } = require("/usr/src/app/dist/byte-plus/signature/sign"),
    {
      getDateTimeNow,
    } = require("/usr/src/app/dist/byte-plus/signature/utils/getDateTimeNow"),
    axios = require("axios"),
    hashing = require("crypto");
  async function api(
    Action,
    q = {},
    body,
    serviceName = "vod",
    host = "vod.byteplusapi.com",
    Version = "2023-01-01",
    region = "ap-singapore-1",
  ) {
    let query = { Action, Version, ...q },
      method = body ? "POST" : "GET",
      headers = { "X-Date": getDateTimeNow() },
      data = body ? JSON.stringify(body) : undefined;
    if (data) headers["Content-Type"] = "application/json";
    const Authorization = sign({
      headers,
      query,
      method,
      serviceName,
      region,
      bodySha: data
        ? hashing.createHash("sha256").update(data).digest("hex")
        : undefined,
    });
    const r = await axios({
      url: "https://" + host + "/?" + new URLSearchParams(query),
      method,
      data,
      headers: { ...headers, Authorization },
      maxRedirects: 0,
      timeout: 13000,
      validateStatus: () => true,
    });
    if (r.data?.ResponseMetadata?.Error || r.status !== 200)
      throw Object.assign(new Error("BytePlus request failed"), {
        code: r.data?.ResponseMetadata?.Error?.Code || r.status,
      });
    return r.data.Result;
  }
  await sync({
    api,
    state: stateClient(),
    certificate: fs.readFileSync("/certificate/tls.crt", "utf8"),
    privateKey: fs.readFileSync("/certificate/tls.key", "utf8"),
  });
}
if (require.main === module)
  main().catch((e) => {
    console.error("VOD certificate sync failed", e.code || e.name);
    process.exitCode = 1;
  });
module.exports = { sync, binding, inspect };
