document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("report-upload-form");
  if (!form) return;
  let uploaded = null;
  document.getElementById("report-file").addEventListener("change", () => { uploaded = null; });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const status = document.getElementById("report-upload-status");
    const button = form.querySelector("button");
    if (!sessionStorage.getItem(ToolTruthAPI.tokenKey)) {
      status.textContent = "Sign in as admin using the link above, then return to Reports.";
      return;
    }
    const file = document.getElementById("report-file").files[0];
    const title = document.getElementById("report-title").value.trim();
    if (!file || !title) return;
    button.disabled = true;
    try {
      if (!uploaded) uploaded = await ToolTruthAPI.upload(file, percent => { status.textContent = `Uploading: ${percent}%`; });
      status.textContent = "Publishing report…";
      await ToolTruthAPI.publish({upload_id: uploaded.id, slug: "reports", title, version: "Report", date: new Date().toISOString().slice(0, 10), authors: "ToolTruth Team", summary: "Project report"});
      location.reload();
    } catch (error) {
      status.textContent = error.message || "Upload failed. Please try again.";
      button.disabled = false;
    }
  });
});
