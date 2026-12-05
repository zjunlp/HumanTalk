const liveDraft = get("live-draft"), liveResult = get("live-result"), compareLive = get("compare-live");
liveDraft.addEventListener("input", () => { liveResult.value = ""; compareLive.disabled = true; get("live-status").textContent = ""; });
get("live-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (!liveDraft.value.trim() || get("generate").disabled) return;
  get("generate").disabled = true; liveDraft.readOnly = true; liveResult.value = ""; compareLive.disabled = true;
  get("live-status").textContent = "已提交。首次加载权重可能较慢，请不要重复提交。";
  try {
    const response = await fetch("./api/polish", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({text:liveDraft.value})});
    if (!response.headers.get("Content-Type")?.includes("application/json")) throw new Error("推理服务暂时不可用。");
    const answer = await response.json();
    if (!response.ok || typeof answer.output !== "string" || !answer.output.trim()) throw new Error(answer.error || "没有获得完整输出。");
    liveResult.value = answer.output;
    compareLive.disabled = Math.max(liveResult.value.length, liveDraft.value.length) > 2000;
    get("live-status").textContent = compareLive.disabled ? "已生成完整稿；输出超过双稿对照工具的长度限制，请在本地核查。" : "已生成，仍需核对数字、限定和 Markdown 结构。";
  } catch (error) { get("live-status").textContent = `未生成：${error.message}`; }
  finally { liveDraft.readOnly = false; get("generate").disabled = false; }
});
compareLive.addEventListener("click", () => {
  showCase("custom"); get("draft").value = liveDraft.value; get("revision").value = liveResult.value;
  get("personal").requestSubmit(); get("bench").scrollIntoView(); get("changes").focus({preventScroll: true});
});
