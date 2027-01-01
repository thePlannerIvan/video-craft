// Inlined at build time. Only host receipts may authorize another delivery.
const receiptStates = new Map();
const receiptLabels = {
  saved: "已保存，尚未通知", queued: "排队中", processing: "正在处理",
  completed: "已完成", failed: "处理失败", "accepted-unverified": "等待确认",
  undelivered: "已保存，未送达",
};
const checkingIds = new Set();
const canRetry = state => state === "saved" || state === "undelivered";
const isTerminal = state => state === "completed" || state === "failed";
function batchLabel(id) {
  return receiptLabels[receiptStates.get(id)] || "等待确认";
}
function acceptReceipt(id, result) {
  const prior = receiptStates.get(id);
  if (isTerminal(prior)) return;
  if (result?.submissionId === id && Object.hasOwn(receiptLabels, result.state)) {
    if (prior === "processing" && !isTerminal(result.state)) return;
    receiptStates.set(id, result.state);
  } else if (!prior && !result?.submissionId && result?.via === "none" && result.woke === false) {
    receiptStates.set(id, "saved");
  } else if (canRetry(prior)) {
    receiptStates.delete(id);
  }
}
function drawReceipt(el, id) {
  el.dataset.batchId = id;
  el.textContent = batchLabel(id);
  for (const mirror of document.querySelectorAll("[data-receipt-for]")) {
    if (mirror.dataset.receiptFor === id) mirror.textContent = el.textContent;
  }
  const state = receiptStates.get(id);
  if (!review?.receipt || isTerminal(state) || state === "processing" || state === "queued") return;
  const button = document.createElement("button");
  button.type = "button";
  const retry = canRetry(state) && !!review.retry && !review.staleHost;
  button.textContent = retry ? "重试通知" : "检查状态";
  button.addEventListener("click", () => checkReceipt(el, retry));
  el.append(" ", button);
}
async function checkReceipt(el, retry = false) {
  const id = el.dataset.batchId;
  if (checkingIds.has(id) || isTerminal(receiptStates.get(id))) return;
  checkingIds.add(id);
  try {
    const result = await review.receipt(id);
    acceptReceipt(id, result);
    if (retry && result?.submissionId === id && canRetry(result.state) && !review.staleHost && canRetry(receiptStates.get(id))) {
      receiptStates.delete(id);
      const notice = result.state === "saved" ? savedNotice(id) : null;
      acceptReceipt(id, notice ? await review.wake(notice) : await review.retry(id));
    }
  } catch {
    if (canRetry(receiptStates.get(id))) receiptStates.delete(id);
  } finally {
    checkingIds.delete(id);
    if (el.dataset.batchId === id) drawReceipt(el, id);
  }
}
async function checkReceipts() {
  if (!review?.receipt || document.hidden) return;
  for (const el of document.querySelectorAll("[data-batch-id]")) await checkReceipt(el);
}
