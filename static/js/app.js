/* Cloud Management System — front-end logic (no framework, no build step). */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (id) => `<svg><use href="#i-${id}"/></svg>`;
  const shq = (s) => (/^[\w@%+=:,./\\-]+$/.test(s) ? s : `'${String(s).replace(/'/g, "'\\''")}'`);

  const state = { status: null, page: null, timers: [], images: [], historyId: 0 };

  // ------------------------------------------------------------------ API
  async function api(method, url, body, isForm = false) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      if (isForm) opts.body = body;
      else { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
    }
    let res, data;
    try {
      res = await fetch(url, opts);
      data = await res.json();
    } catch {
      throw new Error("The server did not answer. Check that app.py is still running.");
    }
    pollHistory();
    if (!data.ok) throw new Error(data.error || `Request failed (${res.status}).`);
    return data.data;
  }

  // --------------------------------------------------------------- toasts
  function toast(title, text = "", kind = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${kind === "err" ? "err" : ""}`;
    el.innerHTML = `${icon(kind === "err" ? "alert" : "check")}<div><b>${esc(title)}</b>${text ? `<span>${esc(text)}</span>` : ""}</div>`;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), kind === "err" ? 9000 : 4500);
  }
  const fail = (title) => (err) => toast(title, err.message, "err");

  function confirmDialog(title, text, okLabel = "Confirm") {
    const dlg = $("#confirm");
    $("#confirm-title").textContent = title;
    $("#confirm-text").textContent = text;
    $("#confirm-ok").textContent = okLabel;
    dlg.showModal();
    return new Promise((resolve) => dlg.addEventListener("close", () => resolve(dlg.returnValue === "ok"), { once: true }));
  }

  async function busy(btn, fn) {
    if (!btn || btn.disabled) return;
    btn.disabled = true; btn.classList.add("busy");
    try { return await fn(); } finally { btn.disabled = false; btn.classList.remove("busy"); }
  }

  function fieldError(form, name, message) {
    const input = form.elements[name];
    const field = input?.closest(".field");
    if (!field) return;
    field.classList.add("invalid");
    let msg = field.querySelector(".field-error");
    if (!msg) { msg = document.createElement("small"); msg.className = "field-error"; field.appendChild(msg); }
    msg.textContent = message;
    input.focus();
  }
  function clearErrors(form) {
    $$(".field.invalid", form).forEach((f) => f.classList.remove("invalid"));
    $$(".field-error", form).forEach((e) => e.remove());
  }
  document.addEventListener("input", (e) => {
    const field = e.target.closest?.(".field.invalid");
    if (field) { field.classList.remove("invalid"); field.querySelector(".field-error")?.remove(); }
  });

  function emptyState(iconId, title, text, isError = false) {
    return `<div class="empty-state ${isError ? "error-state" : ""}">${icon(iconId)}<strong>${esc(title)}</strong><span>${esc(text)}</span></div>`;
  }

  // --------------------------------------------------------------- router
  const loaders = {};
  function route() {
    const page = (location.hash || "#overview").slice(1);
    const section = $(`#page-${page}`) || $("#page-overview");
    const name = section.id.replace("page-", "");
    $$(".page").forEach((p) => p.classList.toggle("active", p === section));
    $$(".sidebar nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === name));
    $("#page-title").textContent = section.dataset.title;
    $("#page-sub").textContent = section.dataset.sub || "";
    document.title = `${section.dataset.title} · Cloud Management System`;
    document.body.classList.remove("nav-open");
    state.timers.forEach(clearInterval); state.timers = [];
    state.page = name;
    loaders[name]?.();
    $("#content").scrollTop = 0;
  }
  window.addEventListener("hashchange", route);
  $("#refresh-btn").addEventListener("click", () => { loadStatus(); loaders[state.page]?.(); });
  $("#menu-btn").addEventListener("click", (e) => { e.stopPropagation(); document.body.classList.toggle("nav-open"); });
  document.addEventListener("click", (e) => { if (document.body.classList.contains("nav-open") && !e.target.closest(".sidebar")) document.body.classList.remove("nav-open"); });

  // --------------------------------------------------------------- status
  async function loadStatus() {
    try {
      const s = await api("GET", "/api/status");
      state.status = s;
      setEngine("#engine-docker", s.docker.available ? "on" : "err", s.docker.available ? `v${s.docker.server}` : "not running", s.docker.message);
      setEngine("#engine-qemu", s.qemu.available ? "on" : "err", s.qemu.available ? (s.qemu.kvm ? "KVM" : "ready") : "not found", s.qemu.path || "Install QEMU");
      applyHostLimits(s.host);
      if (state.page === "overview") renderRack();
    } catch (err) {
      setEngine("#engine-docker", "err", "offline"); setEngine("#engine-qemu", "err", "offline");
    }
  }
  function setEngine(sel, cls, text, title = "") {
    const el = $(sel);
    el.querySelector(".led").className = `led ${cls}`;
    el.querySelector("em").textContent = text;
    el.title = title || "";
  }

  // ------------------------------------------------------------- overview
  let rackData = { vms: [], containers: [], images: [] };
  loaders.overview = async () => {
    const [vms, containers, images] = await Promise.allSettled([api("GET", "/api/vms"), api("GET", "/api/containers"), api("GET", "/api/images")]);
    rackData = {
      vms: vms.status === "fulfilled" ? vms.value : [],
      containers: containers.status === "fulfilled" ? containers.value : [],
      images: images.status === "fulfilled" ? images.value : [],
      dockerError: containers.status === "rejected" ? containers.reason.message : null,
    };
    updateCounts(rackData.vms, rackData.images, rackData.containers);
    renderRack();
  };
  function renderRack() {
    const s = state.status;
    if (s) $("#host-line").textContent = `${s.host.os} · ${s.host.cpus} CPU cores · ${(s.host.memory_mb / 1024).toFixed(1)} GB memory`;
    const runningVMs = rackData.vms.filter((v) => v.status === "running").length;
    $("#rack-totals").innerHTML = `
      <div><b>${runningVMs}/${rackData.vms.length}</b><span>VMs running</span></div>
      <div><b>${rackData.containers.length}</b><span>Containers running</span></div>
      <div><b>${rackData.images.length}</b><span>Images stored</span></div>`;
    let html = `<p class="unit-label">Virtual machines</p>`;
    html += rackData.vms.length
      ? rackData.vms.map((v) => `
        <a class="unit" href="#vms"><span class="led ${v.status === "running" ? "on" : ""}"></span><span class="kind">${icon("server")}</span>
        <b>${esc(v.name)}</b><span class="spec">${v.cpus} vCPU · ${fmtMem(v.memory_mb)} · ${v.disk_gb} GB disk</span><span class="state">${v.status === "running" ? "Running" : "Stopped"}</span></a>`).join("")
      : `<a class="unit empty" href="#vms">No virtual machines yet. Create one</a>`;
    html += `<p class="unit-label">Containers</p>`;
    if (rackData.dockerError) html += `<div class="unit empty">${esc(rackData.dockerError)}</div>`;
    else html += rackData.containers.length
      ? rackData.containers.map((c) => `
        <a class="unit" href="#containers"><span class="led on"></span><span class="kind">${icon("box")}</span>
        <b>${esc(c.name)}</b><span class="spec">${esc(c.image)} · ${esc(c.id.slice(0, 12))}</span><span class="state">${esc(c.status)}</span></a>`).join("")
      : `<a class="unit empty" href="#containers">No containers are running.</a>`;
    $("#rack-units").innerHTML = html;
  }
  function updateCounts(vms, images, containers) {
    if (vms) $("#nav-vms").textContent = vms.length || "";
    if (images) $("#nav-images").textContent = images.length || "";
    if (containers) $("#nav-containers").textContent = containers.length || "";
  }
  const fmtMem = (mb) => (mb >= 1024 ? `${+(mb / 1024).toFixed(1)} GB` : `${mb} MB`);

  // ------------------------------------------------------------------ VMs
  const MEM_STEPS = [256, 512, 1024, 1536, 2048, 3072, 4096, 6144, 8192, 12288, 16384, 24576, 32768, 65536];
  let memSteps = MEM_STEPS;
  const vmForm = $("#vm-form");
  const cpuRange = $("#cpu-range"), memRange = $("#mem-range"), diskRange = $("#disk-range");

  function paintRange(r) { r.style.setProperty("--fill", `${((r.value - r.min) / (r.max - r.min || 1)) * 100}%`); }
  function applyHostLimits(host) {
    const maxCpu = Math.max(1, Math.min(host.cpus, 64));
    if (+cpuRange.max !== maxCpu) { cpuRange.max = maxCpu; if (+cpuRange.value > maxCpu) cpuRange.value = maxCpu; }
    const steps = MEM_STEPS.filter((m) => m <= host.memory_mb);
    if (steps.length !== memSteps.length) {
      const current = memSteps[+memRange.value];
      memSteps = steps.length ? steps : [256];
      memRange.max = memSteps.length - 1;
      let idx = memSteps.findIndex((m) => m >= current);
      memRange.value = idx < 0 ? memSteps.length - 1 : idx;
    }
    updateVmPreview();
  }
  function vmPayload() {
    const f = vmForm.elements;
    return {
      name: f.name.value.trim(),
      cpus: +cpuRange.value,
      memory: memSteps[+memRange.value],
      disk: +diskRange.value,
      iso: f.iso.value.trim() || null,
      display: f.display.value,
      start: f.start.checked,
    };
  }
  function updateVmPreview() {
    const p = vmPayload();
    $("#cpu-out").textContent = p.cpus;
    $("#mem-out").textContent = fmtMem(p.memory);
    $("#disk-out").textContent = `${p.disk} GB`;
    [cpuRange, memRange, diskRange].forEach(paintRange);
    const n = p.name || "my-vm";
    let cmd = `qemu-system-x86_64 -name ${shq(n)} -smp ${p.cpus} -m ${p.memory} -drive file=${n}.qcow2`;
    if (p.iso) cmd += ` -cdrom ${shq(p.iso)}`;
    if (p.display === "headless") cmd += " -display none";
    if (p.display === "vnc") cmd += " -vnc :1";
    $("#vm-preview").textContent = cmd;
  }
  vmForm.addEventListener("input", updateVmPreview);

  vmForm.addEventListener("submit", (e) => {
    e.preventDefault();
    clearErrors(vmForm);
    const p = vmPayload();
    if (!p.name) return fieldError(vmForm, "name", "Give the VM a name.");
    if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$/.test(p.name)) return fieldError(vmForm, "name", "Use letters, digits, '.', '_' or '-'. Start with a letter or digit.");
    if (p.iso && !/\.iso$/i.test(p.iso)) return fieldError(vmForm, "iso", "The path should point to an .iso file.");
    busy(e.submitter, async () => {
      try {
        const vm = await api("POST", "/api/vms", p);
        toast(vm.status === "running" ? "VM created and started" : "VM created", `${vm.name}: ${vm.cpus} vCPU, ${fmtMem(vm.memory_mb)}, ${vm.disk_gb} GB disk`);
        vmForm.elements.name.value = "";
        updateVmPreview();
        loaders.vms();
      } catch (err) {
        if (/name/i.test(err.message) && /exists|valid/i.test(err.message)) fieldError(vmForm, "name", err.message);
        else if (/iso/i.test(err.message)) fieldError(vmForm, "iso", err.message);
        else toast("Could not create the VM", err.message, "err");
      }
    });
  });

  $$("[data-vm-mode]").forEach((b) => b.addEventListener("click", () => {
    $$("[data-vm-mode]").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b); });
    $("#vm-form").hidden = b.dataset.vmMode !== "form";
    $("#vm-file-form").hidden = b.dataset.vmMode !== "file";
  }));

  const drop = $("#drop"), cfgFile = $("#cfg-file");
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove("over")));
  drop.addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer.files.length) { cfgFile.files = e.dataTransfer.files; showFile(); } });
  cfgFile.addEventListener("change", showFile);
  function showFile() {
    const f = cfgFile.files[0];
    drop.classList.toggle("has-file", !!f);
    $("#drop-label").textContent = f ? `${f.name} (${(f.size / 1024).toFixed(1)} KB)` : "Drop a .json or .yaml file here";
  }
  $("#vm-file-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = cfgFile.files[0];
    if (!f) return toast("Choose a configuration file first", "Accepted formats: .json, .yaml, .yml", "err");
    if (!/\.(json|ya?ml)$/i.test(f.name)) return toast("Unsupported file type", "Use a .json, .yaml or .yml file.", "err");
    const fd = new FormData(); fd.append("file", f);
    busy(e.submitter, async () => {
      try {
        const vms = await api("POST", "/api/vms/config", fd, true);
        toast(`Created ${vms.length} VM${vms.length > 1 ? "s" : ""} from ${f.name}`, vms.map((v) => v.name).join(", "));
        cfgFile.value = ""; showFile();
        loaders.vms();
      } catch (err) { toast("Could not create VMs from the file", err.message, "err"); }
    });
  });

  loaders.vms = async () => {
    const list = $("#vm-list");
    try {
      const vms = await api("GET", "/api/vms");
      updateCounts(vms);
      if (!vms.length) { list.innerHTML = emptyState("server", "No virtual machines yet", "Create one with the form, or upload a config file."); return; }
      list.innerHTML = vms.map((v) => {
        const running = v.status === "running";
        return `<div class="item" data-vm="${esc(v.name)}">
          <div class="item-top"><span class="led ${running ? "on" : ""}"></span><b>${esc(v.name)}</b>
            <span class="badge ${running ? "on" : ""}">${running ? "Running" : "Stopped"}</span>
            <div class="actions">
              ${running
                ? `<button class="btn sm" data-act="stop">${icon("stop")}Stop</button>`
                : `<button class="btn sm" data-act="start">${icon("play")}Start</button>
                   <button class="btn sm ghost icon" data-act="delete" aria-label="Delete ${esc(v.name)}" title="Delete">${icon("trash")}</button>`}
            </div></div>
          <div class="specs">
            <span>CPU <b>${v.cpus}</b></span><span>Memory <b>${fmtMem(v.memory_mb)}</b></span><span>Disk <b>${v.disk_gb} GB</b></span>
            <span>Display <b>${esc(v.display)}</b></span>
            ${running && v.pid ? `<span>PID <b>${v.pid}</b></span>` : ""}
            ${v.vnc_address ? `<span>VNC <b>${esc(v.vnc_address)}</b></span>` : ""}
          </div>
          <div class="specs"><span class="path">${esc(v.disk_path)}${v.iso ? `<br>ISO: ${esc(v.iso)}` : ""}</span></div>
        </div>`;
      }).join("");
    } catch (err) { list.innerHTML = emptyState("alert", "Could not load virtual machines", err.message, true); }
  };
  $("#vm-list").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]"); if (!btn) return;
    const name = btn.closest("[data-vm]").dataset.vm, act = btn.dataset.act;
    if (act === "delete" && !(await confirmDialog(`Delete ${name}?`, "The VM and its disk image will be removed. This cannot be undone.", "Delete VM"))) return;
    busy(btn, async () => {
      try {
        if (act === "delete") { await api("DELETE", `/api/vms/${encodeURIComponent(name)}`); toast("VM deleted", name); }
        else { await api("POST", `/api/vms/${encodeURIComponent(name)}/${act}`); toast(act === "start" ? "VM started" : "VM stopped", name); }
        loaders.vms();
      } catch (err) { toast(`Could not ${act} ${name}`, err.message, "err"); }
    });
  });

  // ----------------------------------------------------------- Dockerfile
  const dfForm = $("#df-form"), dfText = $("#df-content"), gutter = $("#df-gutter");
  function syncGutter() {
    const n = dfText.value.split("\n").length;
    gutter.textContent = Array.from({ length: n }, (_, i) => i + 1).join("\n");
    gutter.scrollTop = dfText.scrollTop;
  }
  dfText.addEventListener("input", syncGutter);
  dfText.addEventListener("scroll", () => { gutter.scrollTop = dfText.scrollTop; });
  dfText.addEventListener("keydown", (e) => {
    if (e.key === "Tab" && !e.shiftKey) {
      e.preventDefault();
      const { selectionStart: s, selectionEnd: t } = dfText;
      dfText.setRangeText("    ", s, t, "end"); syncGutter();
    }
  });
  syncGutter();

  let templatesLoaded = false;
  loaders.dockerfile = async () => {
    if (templatesLoaded) return;
    try {
      const t = await api("GET", "/api/dockerfile/templates");
      $("#df-templates").innerHTML = Object.entries(t).map(([k, v]) => `<button type="button" class="chip" data-tpl="${esc(k)}">${esc(v.label)}</button>`).join("");
      $("#df-templates").onclick = (e) => {
        const b = e.target.closest("[data-tpl]"); if (!b) return;
        dfText.value = t[b.dataset.tpl].content; syncGutter(); $("#df-warnings").innerHTML = "";
      };
      templatesLoaded = true;
    } catch (err) { toast("Could not load templates", err.message, "err"); }
  };
  $("#df-load").addEventListener("click", (e) => {
    clearErrors(dfForm);
    const path = dfForm.elements.path.value.trim();
    if (!path) return fieldError(dfForm, "path", "Enter the path of the Dockerfile to open.");
    busy(e.currentTarget, async () => {
      try {
        const r = await api("GET", `/api/dockerfile?path=${encodeURIComponent(path)}`);
        dfText.value = r.content; syncGutter();
        dfForm.elements.path.value = r.path; dfForm.elements.overwrite.checked = true;
        toast("Dockerfile loaded", r.path);
      } catch (err) { fieldError(dfForm, "path", err.message); }
    });
  });
  dfForm.addEventListener("submit", (e) => {
    e.preventDefault(); clearErrors(dfForm);
    const path = dfForm.elements.path.value.trim();
    if (!path) return fieldError(dfForm, "path", "Choose where to save the Dockerfile.");
    if (!dfText.value.trim()) return toast("The Dockerfile is empty", "Write some instructions or pick a template.", "err");
    busy(e.submitter, async () => {
      try {
        const r = await api("POST", "/api/dockerfile", { path, content: dfText.value, overwrite: dfForm.elements.overwrite.checked });
        $("#df-warnings").innerHTML = r.warnings.map((w) => `<li>${icon("alert")}<span>${esc(w)}</span></li>`).join("");
        toast("Dockerfile saved", r.path);
        $("#build-form").elements.dockerfile.value = r.path; updateBuildPreview();
      } catch (err) {
        if (/exists|location|path/i.test(err.message)) fieldError(dfForm, "path", err.message);
        else toast("Could not save the Dockerfile", err.message, "err");
      }
    });
  });

  // ---------------------------------------------------------------- Build
  const buildForm = $("#build-form");
  function updateBuildPreview() {
    const f = buildForm.elements;
    const df = f.dockerfile.value.trim() || "Dockerfile", tag = f.tag.value.trim() || "myapp:1.0";
    const ctx = f.context.value.trim() || df.replace(/[\\/][^\\/]*$/, "") || ".";
    $("#build-preview").textContent = `docker build -t ${shq(tag)} -f ${shq(df)}${f.no_cache.checked ? " --no-cache" : ""} ${shq(ctx)}`;
  }
  buildForm.addEventListener("input", updateBuildPreview); updateBuildPreview();
  buildForm.addEventListener("submit", (e) => {
    e.preventDefault(); clearErrors(buildForm);
    const f = buildForm.elements;
    const body = { dockerfile: f.dockerfile.value.trim(), tag: f.tag.value.trim(), context: f.context.value.trim(), no_cache: f.no_cache.checked };
    if (!body.dockerfile) return fieldError(buildForm, "dockerfile", "Enter the path of the Dockerfile to build.");
    if (!body.tag) return fieldError(buildForm, "tag", "Give the image a name, e.g. myapp:1.0.");
    if (/[A-Z]/.test(body.tag.split(":")[0])) return fieldError(buildForm, "tag", "Image names must be lowercase.");
    const log = $("#build-log"), badge = $("#build-state");
    badge.className = "badge blue"; badge.textContent = "Building";
    log.textContent = `$ ${$("#build-preview").textContent}\n\nBuilding… large images can take a few minutes.`;
    busy(e.submitter, async () => {
      try {
        const r = await api("POST", "/api/images/build", body);
        log.innerHTML = `${esc(r.log.trim())}\n\n<span class="ok">Built ${esc(r.tag)}${r.image_id ? ` (${esc(r.image_id.slice(7, 19))})` : ""}</span>`;
        badge.className = "badge on"; badge.textContent = "Done";
        toast("Image built", r.tag);
      } catch (err) {
        log.innerHTML += `\n\n<span class="err">${esc(err.message)}</span>`;
        badge.className = "badge err"; badge.textContent = "Failed";
        toast("Build failed", err.message.split("\n").slice(-1)[0], "err");
      }
      log.scrollTop = log.scrollHeight;
    });
  });

  // --------------------------------------------------------------- Images
  const imgSearch = $("#img-search");
  function highlight(text, q) {
    if (!q) return esc(text);
    const i = String(text).toLowerCase().indexOf(q.toLowerCase());
    return i < 0 ? esc(text) : esc(text.slice(0, i)) + `<mark>${esc(text.slice(i, i + q.length))}</mark>` + esc(text.slice(i + q.length));
  }
  async function loadImages(q = "") {
    const tbody = $("#img-table tbody");
    try {
      const imgs = await api("GET", `/api/images${q ? `?q=${encodeURIComponent(q)}` : ""}`);
      if (!q) { state.images = imgs; updateCounts(null, imgs); fillImageOptions(); }
      $("#img-clear").hidden = !q;
      const [rq, tq] = q.split(":");
      if (!imgs.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="empty">${q ? `No local image matches “${esc(q)}”. Try Docker Hub to download one.` : "No images yet. Build one or pull one from Docker Hub."}</td></tr>`;
        return;
      }
      tbody.innerHTML = imgs.map((i) => `<tr>
        <td><b>${highlight(i.repository, rq)}</b></td><td>${highlight(i.tag, tq ?? "")}</td>
        <td class="mono">${esc(i.id)}</td><td>${esc(i.created)}</td><td class="num">${esc(i.size)}</td>
        <td><button class="btn sm" data-run="${esc(i.reference)}">${icon("play")}Run</button>
            <button class="btn sm ghost icon" data-copy="${esc(i.reference)}" aria-label="Copy ${esc(i.reference)}" title="Copy name">${icon("copy")}</button></td>
      </tr>`).join("");
    } catch (err) { tbody.innerHTML = `<tr><td colspan="6" class="empty">${esc(err.message)}</td></tr>`; }
  }
  loaders.images = () => { imgSearch.elements.q.value = ""; loadImages(); };
  imgSearch.addEventListener("submit", (e) => { e.preventDefault(); loadImages(imgSearch.elements.q.value.trim()); });
  $("#img-clear").addEventListener("click", () => { imgSearch.elements.q.value = ""; loadImages(); });
  $("#img-table").addEventListener("click", (e) => {
    const run = e.target.closest("[data-run]"), copy = e.target.closest("[data-copy]");
    if (run) { $("#run-form").elements.image.value = run.dataset.run; location.hash = "#containers"; setTimeout(() => $("#run-form").elements.name.focus(), 50); }
    if (copy) copyText(copy.dataset.copy);
  });
  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // Clipboard API refused (no permission or not focused): fall back to a hidden textarea.
      const ta = Object.assign(document.createElement("textarea"), { value: text });
      ta.style.cssText = "position:absolute;left:-9999px";
      document.body.appendChild(ta); ta.select();
      const ok = document.execCommand("copy"); ta.remove();
      if (!ok) return toast("Could not copy", `Select and copy it yourself: ${text}`, "err");
    }
    toast("Copied", text);
  }
  function fillImageOptions() { $("#image-options").innerHTML = state.images.map((i) => `<option value="${esc(i.reference)}">`).join(""); }

  // ----------------------------------------------------------- Containers
  async function loadContainers() {
    const list = $("#ct-list");
    try {
      const cs = await api("GET", "/api/containers");
      updateCounts(null, null, cs);
      $("#ct-updated").textContent = `Updated ${new Date().toLocaleTimeString()}`;
      if (!cs.length) { list.innerHTML = emptyState("box", "No containers are running", "Start one from an image with the form on the right."); return; }
      list.innerHTML = cs.map((c) => `<div class="item" data-ct="${esc(c.id)}" data-name="${esc(c.name)}">
        <div class="item-top"><span class="led on"></span><b>${esc(c.name)}</b><span class="badge on">${esc(c.status)}</span>
          <div class="actions"><button class="btn sm" data-act="stop">${icon("stop")}Stop</button></div></div>
        <div class="specs"><span>Image <b>${esc(c.image)}</b></span><span>ID <b>${esc(c.id.slice(0, 12))}</b></span>
          ${c.ports ? `<span>Ports <b>${esc(c.ports)}</b></span>` : ""}${c.command ? `<span>Command <b>${esc(c.command)}</b></span>` : ""}</div>
      </div>`).join("");
    } catch (err) { list.innerHTML = emptyState("alert", "Could not list containers", err.message, true); }
  }
  loaders.containers = () => {
    loadContainers();
    if (!state.images.length) api("GET", "/api/images").then((i) => { state.images = i; fillImageOptions(); }).catch(() => {});
    state.timers.push(setInterval(loadContainers, 5000));
  };
  $("#ct-list").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-act=stop]"); if (!btn) return;
    const item = btn.closest("[data-ct]"), name = item.dataset.name;
    if (!(await confirmDialog(`Stop ${name}?`, "Docker sends the container a stop signal and waits up to 10 seconds before forcing it.", "Stop container"))) return;
    busy(btn, async () => {
      try { await api("POST", `/api/containers/${encodeURIComponent(item.dataset.ct)}/stop`); toast("Container stopped", name); loadContainers(); }
      catch (err) { toast(`Could not stop ${name}`, err.message, "err"); }
    });
  });
  $("#run-form").addEventListener("submit", (e) => {
    e.preventDefault(); const form = e.target; clearErrors(form);
    const f = form.elements;
    const body = { image: f.image.value.trim(), name: f.name.value.trim(), ports: f.ports.value.trim(), command: f.command.value.trim() };
    if (!body.image) return fieldError(form, "image", "Choose an image to run.");
    busy(e.submitter, async () => {
      try {
        const r = await api("POST", "/api/containers", body);
        toast("Container started", `${body.name || r.id.slice(0, 12)} from ${r.image}`);
        f.name.value = ""; f.command.value = ""; f.ports.value = "";
        loadContainers();
      } catch (err) { toast("Could not run the container", err.message, "err"); }
    });
  });

  // ------------------------------------------------------------------ Hub
  const hubForm = $("#hub-search");
  loaders.hub = () => { if (!$("#hub-results").innerHTML) $("#hub-results").innerHTML = emptyState("cloud", "Search millions of public images", "Official images are marked, and you can pull any result in one click."); };
  hubForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const q = hubForm.elements.q.value.trim(), out = $("#hub-results");
    if (!q) { hubForm.elements.q.focus(); return toast("Enter an image name to search for", "", "err"); }
    busy(e.submitter, async () => {
      out.innerHTML = emptyState("search", `Searching Docker Hub for “${q}”…`, "");
      try {
        const rows = await api("GET", `/api/hub/search?q=${encodeURIComponent(q)}`);
        out.innerHTML = rows.length ? rows.map((r) => `<div class="hub-row">
            <div><h4>${esc(r.name)}${r.official ? `<span class="badge blue">Official</span>` : ""}</h4><p>${esc(r.description || "No description.")}</p></div>
            <span class="stars">${icon("star")}${r.stars.toLocaleString()}</span>
            <button class="btn sm" data-pull="${esc(r.name)}">${icon("download")}Pull</button></div>`).join("")
          : emptyState("search", `Nothing on Docker Hub matches “${q}”`, "Check the spelling or try a shorter name.");
      } catch (err) { out.innerHTML = emptyState("alert", "Docker Hub search failed", err.message, true); }
    });
  });
  async function pull(ref, btn) {
    return busy(btn, async () => {
      toast("Pulling image", `${ref}. This can take a while for large images.`);
      try { const r = await api("POST", "/api/images/pull", { reference: ref }); toast("Image pulled", r.reference); state.images = []; }
      catch (err) { toast(`Could not pull ${ref}`, err.message, "err"); }
    });
  }
  $("#hub-results").addEventListener("click", (e) => { const b = e.target.closest("[data-pull]"); if (b) pull(b.dataset.pull, b); });
  $("#pull-form").addEventListener("submit", (e) => {
    e.preventDefault(); const form = e.target; clearErrors(form);
    const ref = form.elements.reference.value.trim();
    if (!ref) return fieldError(form, "reference", "Enter an image, e.g. nginx:alpine.");
    if (/[A-Z]/.test(ref.split(":")[0])) return fieldError(form, "reference", "Image names must be lowercase.");
    pull(ref, e.submitter);
  });

  // -------------------------------------------------------------- Console
  const consoleEl = $("#console");
  try { if (localStorage.getItem("cms-console") === "collapsed") consoleEl.classList.add("collapsed"); } catch {}
  $("#console-toggle").addEventListener("click", () => {
    consoleEl.classList.toggle("collapsed");
    const collapsed = consoleEl.classList.contains("collapsed");
    $("#console-toggle").setAttribute("aria-expanded", !collapsed);
    try { localStorage.setItem("cms-console", collapsed ? "collapsed" : "open"); } catch {}
  });
  let polling = false;
  async function pollHistory() {
    if (polling) return; polling = true;
    try {
      const res = await fetch(`/api/history?since=${state.historyId}`);
      const { data } = await res.json();
      if (data?.length) {
        const list = $("#console-list");
        list.querySelector(".console-empty")?.remove();
        for (const h of data) {
          state.historyId = Math.max(state.historyId, h.id);
          if (/^docker (version|images|ps)\b/.test(h.command) && h.ok) continue; // routine refreshes stay out of the log
          const li = document.createElement("li");
          li.className = "fresh";
          const t = new Date(h.started_at * 1000).toLocaleTimeString([], { hour12: false });
          li.innerHTML = `<time>${t}</time><span class="dot ${h.ok ? "" : "bad"}"></span><code title="Click to show output">${esc(h.command)}</code><span class="dur">${h.duration < 1 ? `${Math.round(h.duration * 1000)} ms` : `${h.duration.toFixed(1)} s`}</span>`;
          if (h.output?.trim()) {
            const pre = document.createElement("pre"); pre.textContent = h.output.trim(); pre.hidden = h.ok;
            li.appendChild(pre);
            li.querySelector("code").addEventListener("click", () => { pre.hidden = !pre.hidden; });
          }
          list.appendChild(li);
          $("#console-last").textContent = h.command;
        }
        while (list.children.length > 120) list.firstElementChild.remove();
        $("#console-body").scrollTop = $("#console-body").scrollHeight;
      }
    } catch {} finally { polling = false; }
  }

  // ----------------------------------------------------------------- Team
  const teamDialog = $("#team-dialog"), teamForm = $("#team-form"), memberRows = $("#member-rows");
  let team = null;
  const initials = (name) => name.trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase();

  function renderTeam() {
    if (!team) return;
    const n = team.members.length;
    $("#team-count").textContent = n || "";
    const meta = [team.project, team.course, team.supervisor && `Supervised by ${team.supervisor}`].filter(Boolean);
    $("#team-meta").textContent = meta.join(" · ");
    $("#team-list").innerHTML = n
      ? team.members.map((m) => `<div class="member"><span class="avatar" aria-hidden="true">${esc(initials(m.name))}</span>
          <div><b dir="auto">${esc(m.name)}</b>${m.student_id ? `<code>${esc(m.student_id)}</code>` : ""}</div></div>`).join("")
      : `<div class="empty-state">${icon("users")}<strong>No team members yet</strong><span>Add the names of the people who built this project.</span>
         <button class="btn primary" type="button" data-open-team>${icon("plus")}Add team members</button></div>`;
  }
  async function loadTeam() {
    try { team = await api("GET", "/api/team"); renderTeam(); } catch {}
  }
  function memberRow(m = { name: "", student_id: "" }) {
    const li = document.createElement("li");
    li.innerHTML = `<input name="m-name" dir="auto" maxlength="60" placeholder="Full name" aria-label="Member name" value="${esc(m.name)}">
      <input name="m-id" class="mono" maxlength="20" placeholder="2021xxxx" aria-label="Student ID" value="${esc(m.student_id)}">
      <button class="btn ghost icon" type="button" data-remove aria-label="Remove member" title="Remove">${icon("trash")}</button>`;
    memberRows.appendChild(li);
    return li;
  }
  // The password is checked by the server; the page only remembers it until it is reloaded.
  let teamPassword = null;
  const pwDialog = $("#pw-dialog"), pwForm = $("#pw-form"), pwInput = $("#pw-input"), pwError = $("#pw-error");
  function askTeamPassword() {
    if (teamPassword) return openTeamEditor();
    pwInput.value = ""; pwError.hidden = true;
    pwDialog.showModal(); pwInput.focus();
  }
  $("#pw-cancel").addEventListener("click", () => pwDialog.close());
  pwInput.addEventListener("input", () => { pwError.hidden = true; });
  pwForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const password = pwInput.value;
    if (!password) { pwError.textContent = "Enter the password."; pwError.hidden = false; return pwInput.focus(); }
    busy(e.submitter, async () => {
      try {
        await api("POST", "/api/team/unlock", { password });
        teamPassword = password;
        pwDialog.close();
        openTeamEditor();
      } catch (err) {
        pwError.textContent = err.message; pwError.hidden = false;
        pwDialog.classList.remove("shake"); void pwDialog.offsetWidth; pwDialog.classList.add("shake");
        pwInput.select();
      }
    });
  });

  function openTeamEditor() {
    const t = team || { project: "", course: "", supervisor: "", members: [] };
    teamForm.elements.project.value = t.project;
    teamForm.elements.course.value = t.course;
    teamForm.elements.supervisor.value = t.supervisor;
    memberRows.innerHTML = "";
    (t.members.length ? t.members : [undefined, undefined]).forEach((m) => memberRow(m));
    $("#team-error").hidden = true;
    teamDialog.showModal();
    (memberRows.querySelector("input[name=m-name]:placeholder-shown") || teamForm.elements.project).focus();
  }
  $("#team-btn").addEventListener("click", askTeamPassword);
  $("#team-edit").addEventListener("click", askTeamPassword);
  $("#team-list").addEventListener("click", (e) => { if (e.target.closest("[data-open-team]")) askTeamPassword(); });
  $("#team-close").addEventListener("click", () => teamDialog.close());
  $("#team-cancel").addEventListener("click", () => teamDialog.close());
  $("#add-member").addEventListener("click", () => {
    if (memberRows.children.length >= 12) return showTeamError("A team can have at most 12 members.");
    memberRow().querySelector("input").focus();
  });
  memberRows.addEventListener("click", (e) => {
    const b = e.target.closest("[data-remove]");
    if (b) { b.closest("li").remove(); if (!memberRows.children.length) memberRow(); }
  });
  memberRows.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.name === "m-id") { e.preventDefault(); memberRow().querySelector("input").focus(); }
  });
  function showTeamError(msg) { const el = $("#team-error"); el.textContent = msg; el.hidden = false; }
  teamForm.addEventListener("submit", (e) => {
    e.preventDefault();
    $("#team-error").hidden = true;
    const members = [...memberRows.children].map((li) => ({
      name: li.querySelector("[name=m-name]").value.trim(),
      student_id: li.querySelector("[name=m-id]").value.trim(),
    })).filter((m) => m.name || m.student_id);
    const missing = members.findIndex((m) => !m.name);
    if (missing >= 0) {
      memberRows.querySelectorAll("[name=m-name]").forEach((i) => { if (!i.value.trim() && i.closest("li").querySelector("[name=m-id]").value.trim()) i.focus(); });
      return showTeamError(`Member ${missing + 1} has an ID but no name.`);
    }
    const body = { password: teamPassword, project: teamForm.elements.project.value, course: teamForm.elements.course.value, supervisor: teamForm.elements.supervisor.value, members };
    busy(e.submitter, async () => {
      try {
        team = await api("PUT", "/api/team", body);
        renderTeam(); teamDialog.close();
        toast("Team saved", team.members.length ? `${team.members.length} member${team.members.length > 1 ? "s" : ""}` : "No members listed");
      } catch (err) {
        if (/password/i.test(err.message)) { teamPassword = null; teamDialog.close(); toast("Password needed", "Unlock the team again to save your changes.", "err"); }
        else showTeamError(err.message);
      }
    });
  });

  // ----------------------------------------------------------------- boot
  loadTeam();
  updateVmPreview();
  loadStatus().then(route);
  setInterval(loadStatus, 15000);
  setInterval(pollHistory, 2000);
})();
