(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value == null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
  let current = null;

  function fail(text) {
    const node = $("detail-error");
    node.textContent = text || "";
    node.classList.toggle("hidden", !text);
  }

  function severityTag(severity) {
    if (severity === "阻断") return "<span class='tag high'>阻断</span>";
    if (severity === "提醒") return "<span class='tag'>提醒</span>";
    return "<span class='tag'>无标记</span>";
  }

  function render(review) {
    current = review;
    const facts = review.hard_facts;
    const counts = facts.counts;
    const output = review.model_output;
    const plan = review.agent_plan || {};
    $("detail-title").textContent = review.title;
    $("detail-sub").textContent = "复核编号 " + review.review_id + " · " + review.status;
    $("detail-badge").textContent = review.status === "confirmed" ? "已定稿" : "待确认";
    $("m-questions").textContent = counts.questions;
    $("m-candidates").textContent = counts.candidates;
    $("m-flagged").textContent = counts.flagged_questions;
    $("m-coverage").textContent = Math.round(counts.tag_coverage_rate * 100) + "%";
    $("summary").textContent = output.summary;

    const tags = {};
    output.tags.forEach((item) => { tags[item.qid] = item; });

    document.querySelector("#tag-table tbody").innerHTML = facts.questions.map((question) => {
      const tag = tags[question.qid] || {};
      return "<tr><td><strong>" + esc(question.qid) + "</strong><br><span class='muted'>" +
        esc(question.type) + "</span></td><td>" + esc(question.stem) + "</td><td>" +
        (esc(tag.primary_tag) || "（待补录）") + "</td><td>" +
        (esc((tag.secondary_tags || []).join("、")) || "无") + "</td><td>" +
        esc(tag.difficulty || question.difficulty) + "</td><td>" +
        severityTag(question.max_severity) + "<br><span class='muted'>" +
        esc(question.required_verdict || "无需处理") + "</span></td></tr>";
    }).join("");

    $("tags").innerHTML = output.tags.map((item) =>
      "<div class='action'><div class='head'><b>" + esc(item.qid) + "</b>" +
      "<span class='tag'>" + esc(item.primary_tag || "待补录") + "</span>" +
      "<span class='tag'>信心 " + esc(item.confidence) + "</span></div><p>" +
      esc(item.rationale) + "</p><p class='muted'>关联 " +
      (esc((item.secondary_tags || []).join("、")) || "无") + "</p></div>"
    ).join("");

    $("flags").innerHTML = facts.questions.flatMap((question) =>
      question.flags.map((flag) =>
        "<div class='quote'><div class='head'><b>" + esc(flag.code) + "</b>" +
        severityTag(flag.severity) + "</div><p class='said'>" + esc(flag.name) + "</p>" +
        "<p class='muted'>" + esc(question.qid) + " · " + esc(flag.rule_ref) + " · " +
        esc(flag.detail) + " · 锚点 " + esc(flag.anchor) + "</p></div>"
      )
    ).join("");

    $("annotations").innerHTML = output.annotations.map((item) =>
      "<div class='action'><div class='head'><b>" + esc(item.qid) + "</b>" +
      "<span class='tag'>" + esc(item.verdict) + "</span><span class='tag'>" +
      esc(item.issue_codes.join("、")) + "</span></div><p>" + esc(item.suggestion) +
      "</p><p class='muted'>证据 " + esc(item.evidence_refs.join("、")) + "</p></div>"
    ).join("");

    $("checklist").innerHTML = output.checklist.map((item) =>
      "<div class='action'><div class='head'><b>" + esc(item.tag_code) + "</b></div><p>" +
      esc(item.statement) + "</p></div>"
    ).join("");

    $("trace").innerHTML = "<ol>" + (plan.trace || []).map((step) =>
      "<li><b>" + esc(step.action === "tool" ? step.tool : "final") + "</b>（" +
      (step.ok ? "成功" : "失败") + "）：" + esc(step.reason || "") +
      (step.observation_sha256 ? "<br><small class='muted'>观测 " +
        esc(step.observation_sha256.slice(0, 12)) + "…</small>" : "") +
      (step.error ? "<br><small class='muted'>" + esc(step.error) + "</small>" : "") + "</li>"
    ).join("") + "</ol><p class='muted'>" + (plan.step_count || 0) + " 步，" +
      (plan.tool_calls || 0) + " 次工具调用。</p>";

    $("digests").innerHTML =
      "<dt>input</dt><dd>" + esc(review.input_sha256) + "</dd>" +
      "<dt>facts</dt><dd>" + esc(review.hard_facts_sha256) + "</dd>" +
      "<dt>原模型稿</dt><dd>" + esc(review.original_output_sha256 || "—") + "</dd>" +
      "<dt>当前稿</dt><dd>" + esc(review.model_output_sha256) + "</dd>" +
      "<dt>编辑终稿</dt><dd>" + esc(review.edited_output_sha256 || "—") + "</dd>" +
      "<dt>编辑条数</dt><dd>" + esc((review.edit_log || []).length) + "</dd>" +
      "<dt>plan</dt><dd>" + esc(review.plan_sha256 || "—") + "</dd>" +
      "<dt>final</dt><dd>" + esc(review.final_sha256) + "</dd>" +
      "<dt>门禁</dt><dd>" + review.gate.checks.length + " 项全过</dd>";
  }

  async function load() {
    const response = await fetch("/reviews/" + encodeURIComponent(window.REVIEW_ID));
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      fail(body.detail || "标签单不存在");
      return;
    }
    render(body);
  }

  async function confirmReview() {
    if (!current) return;
    const response = await fetch("/reviews/" + encodeURIComponent(current.review_id) + "/confirm", {
      method: "POST",
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      fail(body.detail || "确认失败");
      return;
    }
    fail("");
    await load();
  }

  async function exportCard() {
    if (!current) return;
    const response = await fetch("/reviews/" + encodeURIComponent(current.review_id) + "/card");
    const text = await response.text();
    const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = current.review_id + ".md";
    link.click();
    URL.revokeObjectURL(link.href);
  }

  $("confirm-review").addEventListener("click", confirmReview);
  $("export-card").addEventListener("click", exportCard);
  load();
})();
