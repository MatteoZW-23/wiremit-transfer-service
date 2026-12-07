const createForm = document.querySelector("#create-form");
const historyForm = document.querySelector("#history-form");
const createFeedback = document.querySelector("#create-feedback");
const historyFeedback = document.querySelector("#history-feedback");
const table = document.querySelector("#transfer-table");
const rows = document.querySelector("#transfer-rows");
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
let historyRequest = 0;

function showMessage(element, message, isError = false) {
  element.textContent = message;
  element.dataset.error = isError;
}

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    const detail = data.detail;
    if (Array.isArray(detail)) {
      throw new Error(detail.map(item => item.msg ?? item).join(" "));
    }
    throw new Error(detail || "The request could not be completed.");
  }
  return data;
}

function addCell(row, value) {
  const cell = row.insertCell();
  cell.textContent = value;
  return cell;
}

function renderTransfer(transfer) {
  const row = rows.insertRow();
  const reference = addCell(row, "#" + transfer.id);
  const date = document.createElement("span");
  date.className = "transfer-date";
  date.textContent = dates.format(new Date(transfer.createdAt));
  reference.append(date);
  addCell(row, money.format(transfer.amount));
  addCell(row, money.format(transfer.fee));
  addCell(row, money.format(transfer.total));
  const badge = document.createElement("span");
  badge.className = "badge " + transfer.status;
  badge.textContent = transfer.status;
  addCell(row, "").append(badge);

  const action = addCell(row, "");
  if (transfer.status === "PENDING") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "secondary";
    button.textContent = "Cancel";
    button.setAttribute("aria-label", "Cancel transfer " + transfer.id);
    button.addEventListener("click", () => cancelTransfer(transfer.id, button));
    action.append(button);
  }
}

async function loadHistory(successMessage = "") {
  const requestId = ++historyRequest;
  const fields = new FormData(historyForm);
  const customerId = fields.get("customerId");
  const status = fields.get("status");
  const query = status ? "?" + new URLSearchParams({ status }) : "";
  table.hidden = true;
  showMessage(historyFeedback, "Loading transfers…");

  try {
    const transfers = await request("/customers/" + encodeURIComponent(customerId) + "/transfers" + query);
    if (requestId !== historyRequest) return;
    rows.replaceChildren();
    transfers.forEach(renderTransfer);
    table.hidden = transfers.length === 0;
    const resultMessage = transfers.length ? "" : "No transfers match this selection.";
    showMessage(historyFeedback, [successMessage, resultMessage].filter(Boolean).join(" "));
  } catch (error) {
    if (requestId === historyRequest) showMessage(historyFeedback, error.message, true);
  }
}

async function cancelTransfer(id, button) {
  if (!window.confirm("Cancel transfer #" + id + "?")) return;
  button.disabled = true;
  try {
    await request("/transfers/" + id + "/cancel", { method: "PATCH" });
    await loadHistory("Transfer #" + id + " cancelled.");
  } catch (error) {
    showMessage(historyFeedback, error.message, true);
  } finally {
    button.disabled = false;
  }
}

createForm.addEventListener("submit", async event => {
  event.preventDefault();
  const fields = new FormData(createForm);
  const customerId = Number(fields.get("customerId"));
  const button = createForm.querySelector("button");
  button.disabled = true;
  showMessage(createFeedback, "Creating transfer…");
  try {
    const transfer = await request("/transfers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        customerId,
        recipientId: Number(fields.get("recipientId")),
        amount: fields.get("amount"),
      }),
    });
    showMessage(createFeedback, "Transfer #" + transfer.id + " created. Total " + money.format(transfer.total) + ".");
    createForm.elements.amount.value = "";
    historyForm.elements.customerId.value = customerId;
    historyForm.elements.status.value = "";
    await loadHistory();
  } catch (error) {
    showMessage(createFeedback, error.message, true);
  } finally {
    button.disabled = false;
  }
});

historyForm.addEventListener("submit", event => {
  event.preventDefault();
  loadHistory();
});

loadHistory();
