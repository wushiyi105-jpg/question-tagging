(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value == null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");

  function setError(text) {
    const node = $("error");
    node.textContent = text || "";
    node.classList.toggle("hidden", !text);
  }

  function detailText(detail) {
    if (!detail) return "请求失败";
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail.failures)) return detail.failures.join("；");
    return detail.message || JSON.stringify(detail);
  }

  async function loadSample() {
    const response = await fetch("/sample");
    const sample = await response.json();
    $("case-json").value = JSON.stringify(sample, null, 2);
    $("result-badge").textContent = "样例已载入";
    setError("");
  }

  function render(review) {
    const counts = review.hard_facts.counts;
    const plan = review.agent_plan || {};
    $("result-badge").textContent = "已生成";
    $("review-result").classList.remove("empty");
    $("review-result").innerHTML =
      "<h3>" + esc(review.review_id) + "</h3>" +
      "<p class='muted'>" + esc(review.title) + " · " + esc(review.status) + "</p>" +
      "<p>题目 " + counts.questions + " 道｜候选 " + counts.candidates + " 个｜映射 " +
      counts.mapped_questions + " 道｜待补录 " + counts.unmapped_questions +
      "｜需处理 " + counts.flagged_questions + " 道（阻断 " + counts.blocking_questions +
      "）｜覆盖率 " + Math.round(counts.tag_coverage_rate * 100) + "%</p>" +
      "<div class='inline'><a class='button small primary' href='/detail/" +
      encodeURIComponent(review.review_id) + "'>打开标签单</a>" +
      "<span class='muted'>门禁 " + review.gate.checks.length + " 项全过</span></div>";
    $("plan-summary").innerHTML = "<h3>证据规划</h3><ol>" +
      (plan.trace || []).map((step) =>
        "<li>" + esc(step.action === "tool" ? "查 " + step.tool : "给出标签单") +
        "（" + (step.ok ? "成功" : "失败") + "）：" + esc(step.reason || "") + "</li>"
      ).join("") + "</ol><p class='muted'>" +
      (plan.step_count || 0) + " 步，" + (plan.tool_calls || 0) + " 次工具调用；确认时会逐工具重算。</p>";
  }

  async function runAgent() {
    setError("");
    let payload;
    try {
      payload = JSON.parse($("case-json").value);
    } catch (error) {
      setError("输入不是合法 JSON：" + error.message);
      return;
    }
    $("result-badge").textContent = "运行中";
    const response = await fetch("/agent/reviews", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      $("result-badge").textContent = "未通过";
      setError(detailText(body.detail));
      return;
    }
    render(body);
    refreshHistory();
  }

  async function refreshHistory() {
    const response = await fetch("/reviews");
    const items = await response.json();
    const list = $("review-list");
    if (!items.length) {
      list.textContent = "暂无复核记录。";
      return;
    }
    list.innerHTML = items.map((item) =>
      "<div class='list-row'><div><a href='/detail/" + encodeURIComponent(item.review_id) + "'>" +
      esc(item.review_id) + "</a><br><small>" + esc(item.case_id) + " · " + esc(item.status) +
      " · 题目 " + item.questions + " / 候选 " + item.candidates + " / 需处理 " + item.flagged +
      "</small></div><small>" + esc(item.created_at) + "</small></div>"
    ).join("");
  }

  $("load-sample").addEventListener("click", loadSample);
  $("run-agent").addEventListener("click", runAgent);
  refreshHistory();
})();
