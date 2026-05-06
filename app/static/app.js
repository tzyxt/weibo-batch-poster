const state = {
  accounts: [],
  groups: [],
  templates: [],
  images: [],
  jobs: [],
  activeTab: "post",
  selectedJobId: null,
  selectedPostGroups: new Set(),
  selectedPostAccounts: new Set(),
  selectedPostImages: new Set(),
  accountDraftGroups: new Set(),
};

let hadActiveJob = false;

const titles = {
  post: ["发帖", "选择模板和目标账号，向分组内账号批量发送普通微博。"],
  accounts: ["账号", "添加账号、绑定分组，并为每个账号保存独立微博登录态。"],
  groups: ["分组", "把账号组织成漫画组、电视剧组等运营队列。"],
  templates: ["模板", "保存可复用正文，并用变量为不同账号生成内容。"],
  images: ["图片", "上传图片素材，发帖时可勾选多张配图。"],
  jobs: ["任务", "查看登录和发帖任务的实时状态与日志。"],
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

async function api(path, options = {}) {
  const isForm = options.body instanceof FormData;
  const response = await fetch(path, {
    ...options,
    headers: isForm
      ? { ...(options.headers || {}) }
      : {
          "Content-Type": "application/json",
          ...(options.headers || {}),
        },
  });
  if (!response.ok) {
    let message = `请求失败：${response.status}`;
    try {
      const data = await response.json();
      message = data.detail || message;
    } catch (_) {}
    throw new Error(message);
  }
  return response.json();
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function toast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.add("show");
  window.clearTimeout(toast.timer);
  toast.timer = window.setTimeout(() => node.classList.remove("show"), 2600);
}

async function loadState() {
  const data = await api("/api/state");
  Object.assign(state, data);
  renderAll();
}

function setTab(tab) {
  state.activeTab = tab;
  $$(".nav-item").forEach((button) => button.classList.toggle("active", button.dataset.tab === tab));
  $$(".tab-page").forEach((page) => page.classList.toggle("active", page.id === `tab-${tab}`));
  $("#page-title").textContent = titles[tab][0];
  $("#page-subtitle").textContent = titles[tab][1];
}

function renderAll() {
  renderTemplateSelect();
  renderPostTargets();
  renderAccountGroupPicker();
  renderAccounts();
  renderGroups();
  renderTemplates();
  renderPostImages();
  renderImages();
  renderJobs();
  updateTargetCount();
}

function groupById(id) {
  return state.groups.find((group) => group.id === id);
}

function renderTemplateSelect() {
  const select = $("#post-template");
  const current = select.value;
  select.innerHTML = '<option value="">直接输入内容</option>' + state.templates
    .map((template) => `<option value="${template.id}">${escapeHtml(template.name)}</option>`)
    .join("");
  select.value = state.templates.some((item) => item.id === current) ? current : "";
}

function renderPostTargets() {
  const groups = $("#post-groups");
  groups.innerHTML = state.groups.length
    ? state.groups.map((group) => checkRow("post-group", group.id, group.name, group.color, state.selectedPostGroups.has(group.id))).join("")
    : '<div class="empty">还没有分组，先到「分组」里创建漫画组或电视剧组。</div>';

  const accounts = $("#post-accounts");
  accounts.innerHTML = state.accounts.length
    ? state.accounts.map((account) => {
        const meta = account.group_ids.map((id) => groupById(id)?.name).filter(Boolean).join("、") || "未分组";
        return checkRow("post-account", account.id, `${account.name} · ${meta}`, null, state.selectedPostAccounts.has(account.id));
      }).join("")
    : '<div class="empty">还没有账号，先到「账号」里添加并登录。</div>';

  $$(".post-group").forEach((input) => input.addEventListener("change", () => {
    input.checked ? state.selectedPostGroups.add(input.value) : state.selectedPostGroups.delete(input.value);
    updateTargetCount();
  }));
  $$(".post-account").forEach((input) => input.addEventListener("change", () => {
    input.checked ? state.selectedPostAccounts.add(input.value) : state.selectedPostAccounts.delete(input.value);
    updateTargetCount();
  }));
}

function renderAccountGroupPicker() {
  const node = $("#account-group-picker");
  node.innerHTML = state.groups.length
    ? state.groups.map((group) => checkRow("account-group", group.id, group.name, group.color, state.accountDraftGroups.has(group.id))).join("")
    : '<div class="empty">暂无分组。可以先保存账号，之后再编辑分组。</div>';
  $$(".account-group").forEach((input) => input.addEventListener("change", () => {
    input.checked ? state.accountDraftGroups.add(input.value) : state.accountDraftGroups.delete(input.value);
  }));
}

function checkRow(className, id, label, color, checked = false) {
  const dot = color ? `<span class="tag-dot" style="background:${escapeHtml(color)}"></span>` : "";
  return `
    <label class="check-row">
      <input class="${className}" type="checkbox" value="${escapeHtml(id)}" ${checked ? "checked" : ""} />
      ${dot}
      <span>${escapeHtml(label)}</span>
    </label>
  `;
}

function renderAccounts() {
  $("#account-total").textContent = `${state.accounts.length} 个`;
  const list = $("#account-list");
  list.innerHTML = state.accounts.length ? state.accounts.map((account) => {
    const tags = account.group_ids.map((groupId) => {
      const group = groupById(groupId);
      if (!group) return "";
      return `<span class="tag"><span class="tag-dot" style="background:${escapeHtml(group.color)}"></span>${escapeHtml(group.name)}</span>`;
    }).join("") || '<span class="tag">未分组</span>';
    const statusClass = `status-${account.status || "new"}`;
    return `
      <article class="list-item">
        <div class="item-main">
          <div>
            <div class="item-title">${escapeHtml(account.name)}</div>
            <div class="item-meta">
              状态：<span class="${statusClass}">${escapeHtml(account.status || "new")}</span>
              ${account.last_login_at ? ` · 登录：${escapeHtml(account.last_login_at)}` : ""}
              ${account.last_post_at ? ` · 发帖：${escapeHtml(account.last_post_at)}` : ""}
            </div>
            ${account.note ? `<div class="item-meta">${escapeHtml(account.note)}</div>` : ""}
          </div>
          <div class="item-actions">
            <button class="quiet-button" data-login-account="${account.id}">登录</button>
            <button class="quiet-button" data-edit-account="${account.id}">分组</button>
            <button class="danger-button" data-delete-account="${account.id}">删除</button>
          </div>
        </div>
        <div class="tag-row">${tags}</div>
      </article>
    `;
  }).join("") : '<div class="empty">还没有账号。</div>';

  $$("[data-login-account]").forEach((button) => button.addEventListener("click", () => loginAccount(button.dataset.loginAccount)));
  $$("[data-delete-account]").forEach((button) => button.addEventListener("click", () => deleteAccount(button.dataset.deleteAccount)));
  $$("[data-edit-account]").forEach((button) => button.addEventListener("click", () => editAccountGroups(button.dataset.editAccount)));
}

function renderGroups() {
  $("#group-total").textContent = `${state.groups.length} 个`;
  const list = $("#group-list");
  list.innerHTML = state.groups.length ? state.groups.map((group) => {
    const count = state.accounts.filter((account) => account.group_ids.includes(group.id)).length;
    return `
      <article class="list-item">
        <div class="item-main">
          <div>
            <div class="item-title"><span class="tag-dot" style="background:${escapeHtml(group.color)}"></span> ${escapeHtml(group.name)}</div>
            <div class="item-meta">${count} 个账号</div>
          </div>
          <div class="item-actions">
            <button class="danger-button" data-delete-group="${group.id}">删除</button>
          </div>
        </div>
      </article>
    `;
  }).join("") : '<div class="empty">暂无分组。</div>';

  $$("[data-delete-group]").forEach((button) => button.addEventListener("click", () => deleteGroup(button.dataset.deleteGroup)));
}

function renderTemplates() {
  $("#template-total").textContent = `${state.templates.length} 个`;
  const list = $("#template-list");
  list.innerHTML = state.templates.length ? state.templates.map((template) => `
    <article class="list-item">
      <div class="item-main">
        <div>
          <div class="item-title">${escapeHtml(template.name)}</div>
          <div class="item-meta">${escapeHtml(template.content.slice(0, 90))}${template.content.length > 90 ? "..." : ""}</div>
        </div>
        <div class="item-actions">
          <button class="quiet-button" data-use-template="${template.id}">用于发帖</button>
          <button class="danger-button" data-delete-template="${template.id}">删除</button>
        </div>
      </div>
    </article>
  `).join("") : '<div class="empty">暂无模板。</div>';

  $$("[data-use-template]").forEach((button) => button.addEventListener("click", () => {
    $("#post-template").value = button.dataset.useTemplate;
    applySelectedTemplate();
    setTab("post");
  }));
  $$("[data-delete-template]").forEach((button) => button.addEventListener("click", () => deleteTemplate(button.dataset.deleteTemplate)));
}

function renderPostImages() {
  const node = $("#post-images");
  if (!node) return;
  const existingIds = new Set(state.images.map((image) => image.id));
  state.selectedPostImages.forEach((imageId) => {
    if (!existingIds.has(imageId)) state.selectedPostImages.delete(imageId);
  });
  node.innerHTML = state.images.length
    ? state.images.map((image) => imageChoiceCard(image, state.selectedPostImages.has(image.id))).join("")
    : '<div class="empty">还没有图片。可以到「图片」里先上传。</div>';
  $$(".post-image").forEach((input) => input.addEventListener("change", () => {
    input.checked ? state.selectedPostImages.add(input.value) : state.selectedPostImages.delete(input.value);
    updateImageCount();
  }));
  updateImageCount();
}

function renderImages() {
  const total = $("#image-total");
  if (!total) return;
  total.textContent = `${state.images.length} 张`;
  const list = $("#image-list");
  list.innerHTML = state.images.length
    ? state.images.map((image) => `
      <article class="image-card">
        <img src="${escapeHtml(image.url)}" alt="${escapeHtml(image.original_name)}" loading="lazy" />
        <div class="image-card-body">
          <div class="item-title">${escapeHtml(image.original_name)}</div>
          <div class="item-meta">${escapeHtml(formatBytes(image.size_bytes))} · ${escapeHtml(image.mime_type)}</div>
          <div class="item-actions">
            <button class="quiet-button" data-select-image="${image.id}">用于发帖</button>
            <button class="danger-button" data-delete-image="${image.id}">删除</button>
          </div>
        </div>
      </article>
    `).join("")
    : '<div class="empty">暂无图片。</div>';
  $$("[data-select-image]").forEach((button) => button.addEventListener("click", () => {
    state.selectedPostImages.add(button.dataset.selectImage);
    setTab("post");
    renderPostImages();
    toast("图片已加入本次发帖");
  }));
  $$("[data-delete-image]").forEach((button) => button.addEventListener("click", () => deleteImage(button.dataset.deleteImage)));
}

function imageChoiceCard(image, checked = false) {
  return `
    <label class="image-choice">
      <input class="post-image" type="checkbox" value="${escapeHtml(image.id)}" ${checked ? "checked" : ""} />
      <img src="${escapeHtml(image.url)}" alt="${escapeHtml(image.original_name)}" loading="lazy" />
      <span>${escapeHtml(image.original_name)}</span>
    </label>
  `;
}

function renderJobs() {
  $("#job-total").textContent = `${state.jobs.length} 个`;
  const list = $("#job-list");
  list.innerHTML = state.jobs.length ? state.jobs.map((job) => {
    const statusClass = `status-${job.status}`;
    return `
      <article class="list-item ${job.id === state.selectedJobId ? "selected" : ""}">
        <div class="item-main">
          <div>
            <div class="item-title">${escapeHtml(job.title)}</div>
            <div class="item-meta">
              <span class="${statusClass}">${escapeHtml(job.status)}</span>
              · ${escapeHtml(job.created_at)}
              ${job.meta?.image_count ? ` · 图片 ${escapeHtml(job.meta.image_count)} 张` : ""}
              ${job.summary ? ` · ${escapeHtml(job.summary)}` : ""}
            </div>
          </div>
          <div class="item-actions">
            <button class="quiet-button" data-open-job="${job.id}">日志</button>
          </div>
        </div>
      </article>
    `;
  }).join("") : '<div class="empty">暂无任务。</div>';
  $$("[data-open-job]").forEach((button) => button.addEventListener("click", () => openJob(button.dataset.openJob)));
}

function applySelectedTemplate() {
  const template = state.templates.find((item) => item.id === $("#post-template").value);
  if (template) {
    $("#post-content").value = template.content;
    updateCharCount();
  }
}

function updateCharCount() {
  $("#char-count").textContent = `${$("#post-content").value.length} 字`;
}

function updateImageCount() {
  const count = state.selectedPostImages.size;
  const node = $("#post-image-count");
  if (node) node.textContent = `${count} 张`;
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function collectChecked(selector) {
  return $$(selector).filter((item) => item.checked).map((item) => item.value);
}

function updateTargetCount() {
  const groupIds = new Set(collectChecked(".post-group"));
  const accountIds = new Set(collectChecked(".post-account"));
  const targetIds = new Set();
  state.accounts.forEach((account) => {
    if (accountIds.has(account.id) || account.group_ids.some((groupId) => groupIds.has(groupId))) {
      targetIds.add(account.id);
    }
  });
  $("#target-count").textContent = `${targetIds.size} 个账号`;
}

async function addGroup() {
  await api("/api/groups", {
    method: "POST",
    body: JSON.stringify({
      name: $("#group-name").value,
      color: $("#group-color").value,
    }),
  });
  $("#group-name").value = "";
  toast("分组已创建");
  await loadState();
}

async function deleteGroup(id) {
  if (!window.confirm("删除分组不会删除账号，确定继续？")) return;
  await api(`/api/groups/${id}`, { method: "DELETE" });
  toast("分组已删除");
  await loadState();
}

async function addAccount() {
  await api("/api/accounts", {
    method: "POST",
    body: JSON.stringify({
      name: $("#account-name").value,
      note: $("#account-note").value,
      group_ids: collectChecked(".account-group"),
    }),
  });
  $("#account-name").value = "";
  $("#account-note").value = "";
  state.accountDraftGroups.clear();
  $$(".account-group").forEach((item) => (item.checked = false));
  toast("账号已添加");
  await loadState();
}

async function loginAccount(id) {
  const data = await api(`/api/accounts/${id}/login`, {
    method: "POST",
    body: JSON.stringify({ timeout_sec: 300 }),
  });
  state.selectedJobId = data.job_id;
  setTab("jobs");
  toast("登录浏览器已启动");
  await loadState();
  await openJob(data.job_id);
}

async function deleteAccount(id) {
  if (!window.confirm("删除账号会移除本地浏览器登录态，确定继续？")) return;
  await api(`/api/accounts/${id}`, { method: "DELETE" });
  toast("账号已删除");
  await loadState();
}

async function editAccountGroups(id) {
  const account = state.accounts.find((item) => item.id === id);
  if (!account) return;
  const names = window.prompt(
    "输入分组名称，用逗号分隔。已有分组名称必须完全一致。",
    account.group_ids.map((groupId) => groupById(groupId)?.name).filter(Boolean).join("，"),
  );
  if (names === null) return;
  const wanted = names.split(/[，,]/).map((name) => name.trim()).filter(Boolean);
  const groupIds = state.groups.filter((group) => wanted.includes(group.name)).map((group) => group.id);
  await api(`/api/accounts/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ group_ids: groupIds }),
  });
  toast("账号分组已更新");
  await loadState();
}

async function addTemplate() {
  await api("/api/templates", {
    method: "POST",
    body: JSON.stringify({
      name: $("#template-name").value,
      content: $("#template-content").value,
    }),
  });
  $("#template-name").value = "";
  $("#template-content").value = "";
  toast("模板已保存");
  await loadState();
}

async function deleteTemplate(id) {
  if (!window.confirm("确定删除这个模板？")) return;
  await api(`/api/templates/${id}`, { method: "DELETE" });
  toast("模板已删除");
  await loadState();
}

async function uploadImages() {
  const input = $("#image-files");
  const files = Array.from(input.files || []);
  if (!files.length) {
    toast("请选择图片文件");
    return;
  }
  const form = new FormData();
  files.forEach((file) => form.append("files", file));
  await api("/api/images", {
    method: "POST",
    body: form,
  });
  input.value = "";
  toast("图片已上传");
  await loadState();
}

async function deleteImage(id) {
  if (!window.confirm("确定删除这张图片？")) return;
  await api(`/api/images/${id}`, { method: "DELETE" });
  state.selectedPostImages.delete(id);
  toast("图片已删除");
  await loadState();
}

async function startPostJob() {
  const content = $("#post-content").value;
  const payload = {
    template_id: $("#post-template").value || null,
    content,
    group_ids: collectChecked(".post-group"),
    account_ids: collectChecked(".post-account"),
    image_ids: Array.from(state.selectedPostImages),
    auto_publish: $("#post-auto").checked,
    countdown_sec: Number($("#post-countdown").value || 5),
    concurrency: Number($("#post-concurrency").value || 2),
  };
  const data = await api("/api/post-jobs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  state.selectedJobId = data.job_id;
  setTab("jobs");
  toast(`发帖任务已启动：${data.account_count} 个账号，${data.image_count} 张图`);
  await loadState();
  await openJob(data.job_id);
}

async function openJob(id) {
  state.selectedJobId = id;
  const job = await api(`/api/jobs/${id}`);
  $("#job-status").textContent = job.status;
  $("#job-status").className = `pill status-${job.status}`;
  $("#job-log").textContent = job.logs.length
    ? job.logs.map((log) => `[${log.created_at}] [${log.level}] ${log.message}`).join("\n")
    : "暂无日志。";
  renderJobs();
}

function wireEvents() {
  $$(".nav-item").forEach((button) => button.addEventListener("click", () => setTab(button.dataset.tab)));
  $("#refresh-btn").addEventListener("click", async () => {
    await loadState();
    toast("已刷新");
  });
  $("#add-group-btn").addEventListener("click", guard(addGroup));
  $("#add-account-btn").addEventListener("click", guard(addAccount));
  $("#add-template-btn").addEventListener("click", guard(addTemplate));
  $("#upload-images-btn").addEventListener("click", guard(uploadImages));
  $("#start-post-btn").addEventListener("click", guard(startPostJob));
  $("#post-template").addEventListener("change", applySelectedTemplate);
  $("#post-content").addEventListener("input", updateCharCount);
}

function guard(handler) {
  return async () => {
    try {
      await handler();
    } catch (error) {
      toast(error.message || "操作失败");
    }
  };
}

wireEvents();
loadState().catch((error) => toast(error.message));
setInterval(async () => {
  try {
    const jobs = await api("/api/jobs");
    state.jobs = jobs;
    renderJobs();
    if (state.selectedJobId) await openJob(state.selectedJobId);
    const hasActiveJob = jobs.some((job) => ["queued", "running"].includes(job.status));
    if (hadActiveJob && !hasActiveJob) {
      await loadState();
    }
    hadActiveJob = hasActiveJob;
  } catch (_) {}
}, 3500);
