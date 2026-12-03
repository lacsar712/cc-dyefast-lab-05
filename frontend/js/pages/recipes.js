/* 色牢度染厂台 · recipes
 * df_f05：定方切流锁。列表读拒因、详情对定方态、齐套灯不把定方涂成可回改；
 * 「回改试配」打专用口，409 拒因停在详情条，刷新后由持久化 reject_reason 回显。
 */
(function () {
  const state = { selectedId: null, data: null };
  const esc = (v) => DF.esc(v);

  function lampSpan(r, extraClass) {
    const fixed = r && r.status === "定方";
    const cls = fixed ? "lamp lamp-green" : "lamp lamp-amber";
    const title = fixed
      ? "定方已切流锁定，禁止回改试配"
      : "试配未定方，不得轧染开车";
    return `<span class="${cls} ${extraClass || ""}" title="${esc(title)}"></span>`;
  }

  function detailHtml(r) {
    if (!r) {
      return `<div class="recipe-detail-title">配方详情条</div>
        <div class="recipe-detail-meta muted">点击列表行查看定方态、切流锁与回改拒因</div>`;
    }
    const fixed = r.status === "定方";
    const reject = r.reject_reason || "";
    const lock = r.lock_no
      ? `<span class="lock-badge">🔒 ${esc(r.lock_no)}${r.pad_run_no ? " · 物化包 " + esc(r.pad_run_no) : ""}</span>`
      : "";
    const rejectBlock = reject
      ? `<div class="reject-line"><strong>回改拒因（停在配方详情条）：</strong>${esc(reject)}${
          r.reject_count ? ` <span class="muted">（已拒回 ${r.reject_count} 次）</span>` : ""
        }</div>`
      : `<div class="reject-line reject-empty">尚无回改尝试；定方后点「回改试配」会被定方切流锁立即拒绝，配方保持定方、不增试配行。</div>`;
    return `
      <div class="detail-row">
        <span class="status-badge ${fixed ? "st-ok" : "st-warn"}">${esc(r.status)}</span>
        <strong class="detail-recipe-no">${esc(r.recipe_no)}</strong>
        <span class="muted">${esc(r.lot_no)} · ${esc(r.dye_code)}</span>
        ${lock}
      </div>
      <div class="detail-row meta">
        <span class="inline-lamp">齐套灯 ${lampSpan(r)}<span class="lamp-text">${fixed ? "绿 · 定方齐套可开车" : "黄 · 试配"}</span></span>
        <span>回改开关：<b class="${fixed ? "st-bad" : "muted"}">${fixed ? "锁死 · 定方禁回改试配" : "非定方 · 无需回改"}</b></span>
        <span>拒回次数：<b>${Number(r.reject_count || 0)}</b></span>
      </div>
      ${rejectBlock}`;
  }

  function renderDetail() {
    const box = document.getElementById("recipe-detail-bar");
    if (!box) return;
    const items = (state.data && state.data.items) || [];
    const r = items.find((x) => x.id === state.selectedId) || null;
    box.innerHTML = `${lampSpan(r)}<div class="recipe-detail-body">${detailHtml(r)}</div>`;
  }

  function renderBoard(data) {
    state.data = data || {};
    const items = state.data.items || [];
    const host = document.getElementById("data-table");
    if (!host) return;
    if (!items.length) {
      host.innerHTML = "<p class='muted'>暂无数据</p>";
      renderDetail();
      return;
    }
    if (!state.selectedId || !items.some((r) => r.id === state.selectedId)) {
      const qiuxiang = items.find((r) => r.recipe_no === "RC-秋香-C");
      const firstFixed = items.find((r) => r.status === "定方");
      state.selectedId = (qiuxiang || firstFixed || items[0]).id;
    }
    const canWrite = DF.session ? !!DF.session.can_write : true;
    const head = ["选", "配方号", "坯布批号", "染料代号", "状态", "齐套灯", "切流锁", "回改拒因", "操作"];
    const body = items.map((r) => {
      const fixed = r.status === "定方";
      const selected = r.id === state.selectedId ? " row-selected" : "";
      const rejectCell = r.reject_reason
        ? `<span class="reject-cell" title="${esc(r.reject_reason)}">${esc(r.reject_reason)}${
            r.reject_count ? `（×${r.reject_count}）` : ""
          }</span>`
        : `<span class="muted">—</span>`;
      const action = fixed
        ? `<button type="button" class="btn-revert" data-revert="${r.id}"${canWrite ? "" : " disabled"}>回改试配</button>`
        : `<button type="button" class="btn-revert btn-revert-off" disabled title="仅定方配方受切流锁保护">已试配</button>`;
      const lockCell = r.lock_state === "锁定"
        ? `<span class="st-ok lock-cell">🔒 ${esc(r.lock_no || "锁定")}</span>`
        : `<span class="muted">—</span>`;
      return `<tr class="recipe-row${selected}" data-select="${r.id}">
        <td class="pick-cell"><input type="radio" name="recipe-pick" aria-label="选择 ${esc(r.recipe_no)}"${
          r.id === state.selectedId ? " checked" : ""
        } data-pick="${r.id}" /></td>
        <td><strong>${esc(r.recipe_no)}</strong></td>
        <td>${esc(r.lot_no)}</td>
        <td>${esc(r.dye_code)}</td>
        <td><span class="${DF.STATUS_CLASS[r.status] || ""}">${esc(r.status)}</span></td>
        <td><span class="inline-lamp">${lampSpan(r)}<span class="lamp-text">${fixed ? "齐" : "试"}</span></span></td>
        <td>${lockCell}</td>
        <td class="reject-td">${rejectCell}</td>
        <td class="action-td">${action}</td>
      </tr>`;
    }).join("");
    host.innerHTML = `<table class="data recipe-board"><thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>`;
    renderDetail();
  }

  async function onRevert(id) {
    const r = ((state.data && state.data.items) || []).find((x) => x.id === id);
    if (r && r.status !== "定方") {
      DF.flash("该配方已是试配；切流锁只挡「定方→试配」回改", true);
      return;
    }
    DF.flash(`已对 ${r ? r.recipe_no : id} 发起回改试配，等待切流锁判定…`, false);
    try {
      const res = await DF.api("POST", `/api/recipes/${id}/revert`, {});
      DF.flash(res && res.ok ? "回改已受理" : "回改被拒", !(res && res.ok));
    } catch (ex) {
      const msg = String(ex.message || ex);
      DF.flash(msg, true);
      // 拒因立即停在配方详情条；随后刷新会回显持久化的 reject_reason。
      const box = document.getElementById("recipe-detail-bar");
      if (box) {
        box.innerHTML = `${lampSpan(r)}<div class="recipe-detail-body">
          <div class="detail-row"><span class="status-badge st-ok">定方</span>
            <strong class="detail-recipe-no">${esc(r ? r.recipe_no : id)}</strong>
            <span class="lock-badge">定方切流锁 · 拒回</span></div>
          <div class="reject-line"><strong>回改拒因：</strong>${esc(msg)}</div>
        </div>`;
      }
    } finally {
      document.getElementById("btn-refresh")?.click();
    }
  }

  // 事件委托：表格每次刷新都重建，监听挂在静态容器上。
  document.getElementById("data-table")?.addEventListener("click", (e) => {
    const rv = e.target.closest ? e.target.closest("[data-revert]") : null;
    if (rv) {
      e.preventDefault();
      e.stopPropagation();
      if (!rv.disabled) onRevert(Number(rv.dataset.revert));
      return;
    }
    const tr = e.target.closest ? e.target.closest("tr.recipe-row[data-select]") : null;
    if (tr) {
      state.selectedId = Number(tr.dataset.select);
      renderBoard(state.data);
    }
  });

  DF.bindPage({
    active: "recipes",
    apiBase: "/api/recipes",
    preferredKeys: ["id", "recipe_no", "lot_no", "dye_code", "status", "note"],
    formMap: {},
    renderTable: renderBoard,
  });
})();
