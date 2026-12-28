/* Sentinel share card — rendered in the browser so Devanagari renders correctly.
 * Vanilla JS, no build step. All values enter via textContent only.
 * Exported as window.SentinelCard for app.js. */

"use strict";

(function scopeCard() {
  function pct(bp) {
    const value = Number(bp);
    if (!Number.isFinite(value)) return "—";
    return `${Math.floor(value / 100)}.${String(value % 100).padStart(2, "0")}%`;
  }

  function fieldRows(revealed) {
    const rows = [];
    const add = (label, value) => {
      if (value !== undefined && value !== null && value !== "") rows.push({ label, value });
    };
    add("Name", revealed.name);
    add("College", revealed.college);
    if (Array.isArray(revealed.skills)) {
      for (const skill of revealed.skills) {
        if (skill && typeof skill === "object" && skill.tag !== undefined) {
          add(String(skill.tag), `level ${skill.level} · ${skill.events} events · ${pct(skill.success_bp)} success`);
        }
      }
    }
    if (revealed.stats && typeof revealed.stats === "object") {
      const stats = revealed.stats;
      add("Sessions", stats.sessions);
      add("Completed tasks", stats.completed);
      add("Success rate", pct(stats.success_bp));
      add("Work logged", `${stats.work_hours} h`);
      add("Artifacts", stats.artifacts);
    }
    if (typeof revealed.summary_en === "string") add("Summary (English)", revealed.summary_en);
    const hiMr = revealed["summary_hi|mr"];
    if (hiMr && typeof hiMr === "object") {
      if (typeof hiMr.hi === "string") add("Summary (हिंदी)", hiMr.hi);
      if (typeof hiMr.mr === "string") add("Summary (मराठी)", hiMr.mr);
    }
    const limitations = revealed.limitations;
    if (limitations && typeof limitations === "object") {
      if (typeof limitations.en === "string") add("Limitations (English)", limitations.en);
      if (typeof limitations.hi === "string") add("Limitations (हिंदी)", limitations.hi);
      if (typeof limitations.mr === "string") add("Limitations (मराठी)", limitations.mr);
    } else {
      add("Limitations", limitations);
    }
    return rows;
  }

  function buildCard(options) {
    const card = document.createElement("div");
    card.className = "share-card";

    const head = document.createElement("div");
    head.className = "share-card-head";
    const mark = document.createElement("span");
    mark.className = "brand-mark";
    mark.setAttribute("aria-hidden", "true");
    mark.textContent = "S";
    const title = document.createElement("div");
    const h2 = document.createElement("h2");
    h2.textContent = "Verified skill record";
    const sub = document.createElement("p");
    sub.textContent = `Issued by ${options.issuer} · status ${options.validationStatus}`;
    title.append(h2, sub);
    head.append(mark, title);
    card.appendChild(head);

    if (options.qrUrl) {
      const qr = document.createElement("img");
      qr.className = "share-card-qr";
      qr.src = options.qrUrl;
      qr.alt = "QR code linking to the verification page";
      card.appendChild(qr);
    }

    const rowsList = document.createElement("dl");
    rowsList.className = "share-card-rows";
    for (const row of fieldRows(options.revealed || {})) {
      const dt = document.createElement("dt");
      dt.textContent = row.label;
      const dd = document.createElement("dd");
      dd.textContent = String(row.value);
      rowsList.append(dt, dd);
    }
    card.appendChild(rowsList);

    const foot = document.createElement("div");
    foot.className = "share-card-foot";
    const footLine = document.createElement("p");
    footLine.textContent = `For ${options.audience} · expires ${options.expiresLabel}`;
    const hashLine = document.createElement("p");
    hashLine.className = "mono";
    hashLine.textContent = `hash ${options.recordHash || ""}`;
    const proofLine = document.createElement("p");
    proofLine.textContent =
      "Proves integrity, issuer and time — not skill or authorship. Evidence is only as trustworthy as the log source.";
    foot.append(footLine, hashLine, proofLine);
    card.appendChild(foot);
    return card;
  }

  window.SentinelCard = { buildCard };
})();
