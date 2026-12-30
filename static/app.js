const state = {
  user: null,
  entries: [],
  activeTab: "ledger",
};

const $ = (id) => document.getElementById(id);

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const msg = (data && data.detail) || `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data;
}

function fmtNum(n, digits = 3) {
  return Number(n || 0).toFixed(digits);
}

function fmtCurrency(n) {
  return "₹ " + Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmtIst(iso) {
  return new Date(iso).toLocaleString("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  });
}

function isoToIstInput(iso) {
  const d = new Date(iso);
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(d);
  const get = (t) => parts.find((p) => p.type === t)?.value || "00";
  return `${get("year")}-${get("month")}-${get("day")}T${get("hour")}:${get("minute")}`;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// ---------- Live Calculations ----------
function updateEntryCalc(prefix = "f") {
  const gross = parseFloat($(`${prefix}-gross`).value) || 0;
  const less = parseFloat($(`${prefix}-less`).value) || 0;
  const net = Math.max(0, gross - less);
  const labour = parseFloat($(`${prefix}-labour`).value) || 0;
  const amount = net * labour;

  $(`${prefix}-net-display`).textContent = `${net.toFixed(3)} g`;
  $(`${prefix}-amount-display`).textContent = fmtCurrency(amount);
  return { gross, less, net, labour, amount };
}

["f-gross", "f-less", "f-labour"].forEach((id) => {
  $(id).addEventListener("input", () => updateEntryCalc("f"));
});
$("calc-labour-btn").addEventListener("click", () => {
  updateEntryCalc("f");
  $("f-labour").focus();
});

["e-gross", "e-less", "e-labour"].forEach((id) => {
  $(id).addEventListener("input", () => updateEntryCalc("e"));
});

// ---------- Auth ----------
$("show-login-btn").addEventListener("click", () => {
  $("show-login-btn").classList.add("active");
  $("show-register-btn").classList.remove("active");
  $("login-form").hidden = false;
  $("register-form").hidden = true;
});

$("show-register-btn").addEventListener("click", () => {
  $("show-register-btn").classList.add("active");
  $("show-login-btn").classList.remove("active");
  $("register-form").hidden = false;
  $("login-form").hidden = true;
});

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("login-error").hidden = true;
  try {
    state.user = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: $("login-username").value,
        password: $("login-password").value,
      }),
    });
    renderSession();
  } catch (err) {
    $("login-error").textContent = err.message;
    $("login-error").hidden = false;
  }
});

$("register-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("reg-error").hidden = true;
  $("reg-success").hidden = true;
  try {
    await api("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({
        name: $("reg-name").value,
        username: $("reg-username").value,
        password: $("reg-password").value,
      }),
    });
    $("reg-success").textContent = "Account requested! Ask the Owner to approve your access, then sign in.";
    $("reg-success").hidden = false;
    $("register-form").reset();
  } catch (err) {
    $("reg-error").textContent = err.message;
    $("reg-error").hidden = false;
  }
});

$("logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" });
  state.user = null;
  state.entries = [];
  renderSession();
});

// ---------- Navigation (Owner Only) ----------
document.querySelectorAll("#owner-nav .tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.activeTab = btn.dataset.tab;
    document.querySelectorAll("#owner-nav .tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
    renderOwnerTabs();
  });
});

function renderOwnerTabs() {
  $("ledger-section").hidden = state.activeTab !== "ledger";
  $("entry-section").hidden = state.activeTab !== "add";
  $("users-section").hidden = state.activeTab !== "users";
  if (state.activeTab === "ledger") loadEntries();
  if (state.activeTab === "users") loadUsers();
}

function renderSession() {
  const u = state.user;
  if (!u) {
    $("topbar").hidden = true;
    $("auth-view").hidden = false;
    $("main-view").hidden = true;
    $("pending-view").hidden = true;
    return;
  }

  $("auth-view").hidden = true;
  $("topbar").hidden = false;
  $("user-name").textContent = u.name;
  $("user-role-badge").textContent = u.role;

  if (u.role === "pending") {
    $("pending-view").hidden = false;
    $("main-view").hidden = true;
    $("owner-nav").hidden = true;
    return;
  }

  $("pending-view").hidden = true;
  $("main-view").hidden = false;

  if (u.role === "owner") {
    $("owner-nav").hidden = false;
    state.activeTab = "ledger";
    document.querySelectorAll("#owner-nav .tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === "ledger"));
    renderOwnerTabs();
  } else {
    // Entry user: ONLY entry form; no ledger, no totals, no edit, no delete
    $("owner-nav").hidden = true;
    $("ledger-section").hidden = true;
    $("users-section").hidden = true;
    $("entry-section").hidden = false;
  }
}

// ---------- Entry Creation ----------
$("entry-reset-btn").addEventListener("click", () => {
  $("entry-form").reset();
  $("f-pieces").value = "1";
  $("f-less").value = "0";
  $("f-labour").value = "0";
  $("entry-error").hidden = true;
  $("entry-success").hidden = true;
  updateEntryCalc("f");
});

$("entry-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("entry-error").hidden = true;
  $("entry-success").hidden = true;

  const gross = parseFloat($("f-gross").value);
  const less = parseFloat($("f-less").value || "0");
  if (less > gross) {
    $("entry-error").textContent = "Less weight cannot be greater than gross weight.";
    $("entry-error").hidden = false;
    return;
  }

  try {
    await api("/api/entries", {
      method: "POST",
      body: JSON.stringify({
        item_name: $("f-item").value,
        party_name: $("f-party").value,
        category: $("f-category").value,
        pieces: $("f-pieces").value,
        gross_weight: $("f-gross").value,
        less_weight: $("f-less").value || "0",
        labour: $("f-labour").value || "0",
        notes: $("f-notes").value,
      }),
    });
    $("entry-form").reset();
    $("f-pieces").value = "1";
    $("f-less").value = "0";
    $("f-labour").value = "0";
    updateEntryCalc("f");
    $("entry-success").textContent = "Entry completed and saved!";
    $("entry-success").hidden = false;
    $("f-item").focus();
  } catch (err) {
    $("entry-error").textContent = err.message;
    $("entry-error").hidden = false;
  }
});

// ---------- Owner Ledger ----------
function filterQueryString() {
  const p = new URLSearchParams();
  if ($("filter-q").value.trim()) p.set("q", $("filter-q").value.trim());
  if ($("filter-from").value) p.set("date_from", $("filter-from").value);
  if ($("filter-to").value) p.set("date_to", $("filter-to").value);
  const s = p.toString();
  return s ? `?${s}` : "";
}

async function loadEntries() {
  if (!state.user || state.user.role !== "owner") return;
  try {
    const data = await api(`/api/entries${filterQueryString()}`);
    state.entries = data.entries;
    const t = data.totals;
    $("kpi-count").textContent = t.count;
    $("kpi-pieces").textContent = t.total_pieces;
    $("kpi-gross").textContent = `${fmtNum(t.total_gross_weight)} g`;
    $("kpi-less").textContent = `${fmtNum(t.total_less_weight)} g`;
    $("kpi-net").textContent = `${fmtNum(t.total_net_weight)} g`;
    $("kpi-amount").textContent = fmtCurrency(t.total_amount);

    const tbody = $("entries-tbody");
    if (!data.entries.length) {
      tbody.innerHTML = `<tr><td colspan="13" class="empty-cell">No weight entries found.</td></tr>`;
      return;
    }
    tbody.innerHTML = data.entries
      .map(
        (r) => `
      <tr>
        <td>${escapeHtml(fmtIst(r.created_at))}</td>
        <td>${escapeHtml(r.entered_by)}</td>
        <td class="wrap"><strong>${escapeHtml(r.item_name)}</strong></td>
        <td>${escapeHtml(r.party_name || "—")}</td>
        <td>${escapeHtml(r.category)}</td>
        <td class="num">${r.pieces}</td>
        <td class="num">${fmtNum(r.gross_weight)}</td>
        <td class="num">${fmtNum(r.less_weight)}</td>
        <td class="num"><strong>${fmtNum(r.net_weight)}</strong></td>
        <td class="num">${fmtNum(r.labour, 2)}</td>
        <td class="num"><strong>${fmtCurrency(r.amount)}</strong></td>
        <td class="wrap">${escapeHtml(r.notes || "")}</td>
        <td class="no-print">
          <div class="row-actions">
            <button type="button" class="btn btn-outline btn-xs" onclick="openEditModal('${r.id}')">Edit</button>
            <button type="button" class="btn btn-danger btn-xs" onclick="deleteEntry('${r.id}')">Delete</button>
          </div>
        </td>
      </tr>`
      )
      .join("");
  } catch (err) {
    $("entries-tbody").innerHTML = `<tr><td colspan="13" class="empty-cell">${escapeHtml(err.message)}</td></tr>`;
  }
}

["filter-q", "filter-from", "filter-to"].forEach((id) => {
  $(id).addEventListener("input", loadEntries);
});
$("filter-clear-btn").addEventListener("click", () => {
  $("filter-q").value = "";
  $("filter-from").value = "";
  $("filter-to").value = "";
  loadEntries();
});
$("export-csv-btn").addEventListener("click", () => {
  window.location.href = `/api/entries/csv${filterQueryString()}`;
});
$("backup-json-btn").addEventListener("click", () => {
  window.location.href = "/api/backup";
});
$("print-btn").addEventListener("click", () => window.print());

window.openEditModal = (id) => {
  const r = state.entries.find((x) => x.id === id);
  if (!r) return;
  $("e-id").value = r.id;
  $("e-item").value = r.item_name;
  $("e-party").value = r.party_name || "";
  $("e-category").value = r.category || "Gold";
  $("e-pieces").value = r.pieces;
  $("e-datetime").value = isoToIstInput(r.created_at);
  $("e-gross").value = r.gross_weight;
  $("e-less").value = r.less_weight;
  $("e-labour").value = r.labour;
  $("e-notes").value = r.notes || "";
  $("edit-error").hidden = true;
  updateEntryCalc("e");
  $("edit-modal").hidden = false;
};

function closeEditModal() {
  $("edit-modal").hidden = true;
}
$("close-edit-btn").addEventListener("click", closeEditModal);
$("cancel-edit-btn").addEventListener("click", closeEditModal);

$("edit-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("edit-error").hidden = true;
  const id = $("e-id").value;
  try {
    await api(`/api/entries/${id}`, {
      method: "PATCH",
      body: JSON.stringify({
        item_name: $("e-item").value,
        party_name: $("e-party").value,
        category: $("e-category").value,
        pieces: $("e-pieces").value,
        gross_weight: $("e-gross").value,
        less_weight: $("e-less").value || "0",
        labour: $("e-labour").value || "0",
        notes: $("e-notes").value,
        local_datetime: $("e-datetime").value,
      }),
    });
    closeEditModal();
    loadEntries();
  } catch (err) {
    $("edit-error").textContent = err.message;
    $("edit-error").hidden = false;
  }
});

window.deleteEntry = async (id) => {
  if (!confirm("Delete this weight entry permanently?")) return;
  await api(`/api/entries/${id}`, { method: "DELETE" });
  loadEntries();
};

// ---------- Owner User Management ----------
async function loadUsers() {
  if (!state.user || state.user.role !== "owner") return;
  const data = await api("/api/users");
  $("users-tbody").innerHTML = data.users
    .map(
      (u) => `
    <tr>
      <td>${escapeHtml(u.name)}</td>
      <td>${escapeHtml(u.username)}</td>
      <td>
        <select onchange="changeUserRole('${u.id}', this.value)">
          <option value="entry" ${u.role === "entry" ? "selected" : ""}>entry</option>
          <option value="owner" ${u.role === "owner" ? "selected" : ""}>owner</option>
          <option value="pending" ${u.role === "pending" ? "selected" : ""}>pending</option>
        </select>
      </td>
      <td>
        ${u.id === state.user.id ? '<span class="muted">You</span>' : `<button class="btn btn-danger btn-xs" onclick="deleteUser('${u.id}')">Remove</button>`}
      </td>
    </tr>`
    )
    .join("");
}

window.changeUserRole = async (id, role) => {
  try {
    await api(`/api/users/${id}/role`, {
      method: "PATCH",
      body: JSON.stringify({ role }),
    });
    loadUsers();
  } catch (err) {
    alert(err.message);
    loadUsers();
  }
};

window.deleteUser = async (id) => {
  if (!confirm("Remove this user?")) return;
  try {
    await api(`/api/users/${id}`, { method: "DELETE" });
    loadUsers();
  } catch (err) {
    alert(err.message);
  }
};

$("create-user-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("cu-error").hidden = true;
  try {
    await api("/api/users", {
      method: "POST",
      body: JSON.stringify({
        name: $("cu-name").value,
        username: $("cu-username").value,
        password: $("cu-password").value,
        role: $("cu-role").value,
      }),
    });
    $("create-user-form").reset();
    loadUsers();
  } catch (err) {
    $("cu-error").textContent = err.message;
    $("cu-error").hidden = false;
  }
});

$("change-pw-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("cp-error").hidden = true;
  $("cp-success").hidden = true;
  try {
    await api("/api/auth/change-password", {
      method: "POST",
      body: JSON.stringify({
        current_password: $("cp-current").value,
        new_password: $("cp-new").value,
      }),
    });
    $("change-pw-form").reset();
    $("cp-success").textContent = "Password updated!";
    $("cp-success").hidden = false;
  } catch (err) {
    $("cp-error").textContent = err.message;
    $("cp-error").hidden = false;
  }
});

// ---------- Boot ----------
(async function init() {
  try {
    state.user = await api("/api/me");
  } catch {
    state.user = null;
  }
  updateEntryCalc("f");
  renderSession();
})();
