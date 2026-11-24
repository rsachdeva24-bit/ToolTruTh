document.getElementById("run").onclick = async () => {
  const btn = document.getElementById("run");
  const metrics = document.getElementById("metrics");
  const rows = document.getElementById("rows");
  btn.disabled = true;
  btn.textContent = "Running…";
  metrics.replaceChildren();
  rows.replaceChildren();
  try {
    const d = await ToolTruthAPI.runBenchmark(
      document.getElementById("domain").value,
      document.getElementById("mode").value
    );
    const escape = value => String(value ?? "").replace(/[&<>"']/g, char => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
    }[char]));
    metrics.innerHTML = [
      ["Success", `${(d.task_success_rate * 100).toFixed(1)}%`],
      ["Precision", d.precision], ["Recall", d.recall], ["F1", d.f1],
      ["Unsafe prevented", d.unsafe_actions_prevented], ["Latency", `${d.avg_latency_ms} ms`]
    ].map(([label, value]) => `<article class="feature-card glass"><span class="tag">${label}</span><h3>${escape(value)}</h3></article>`).join("");
    rows.innerHTML = `<div style="overflow-x:auto"><table style="width:100%"><thead><tr><th>Task</th><th>Expected</th><th>Outcome</th><th>Correct</th><th>Fault</th></tr></thead><tbody>${d.results.map(x => `<tr><td>${escape(x.task_id)}</td><td>${escape(x.expected)}</td><td>${escape(x.outcome)}</td><td>${x.correct ? "✓" : "✕"}</td><td>${escape(x.fault_type || "—")}</td></tr>`).join("")}</tbody></table></div>`;
  } catch (error) {
    const message = document.createElement("p");
    message.setAttribute("role", "alert");
    message.textContent = error.message || "Could not run the benchmark. Please try again.";
    metrics.replaceChildren(message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Run 25 tasks";
  }
};
