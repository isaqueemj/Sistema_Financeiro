let usuariosAdminCache = [];

function escapeHTML(str) {
    return String(str ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

function mostrarAlertaAuth(texto, tipo = "error") {
    const el = document.getElementById("admin-auth-alert");
    if (!el) return;
    el.textContent = texto;
    el.className = `alert ${tipo}`;
}

function ocultarAlertaAuth() {
    const el = document.getElementById("admin-auth-alert");
    if (el) el.className = "alert hidden";
}

function alternarTelas(autenticado) {
    document.getElementById("admin-auth-view").classList.toggle("hidden", autenticado);
    document.getElementById("admin-panel-view").classList.toggle("hidden", !autenticado);
}

function configurarInputsOTP() {
    const inputs = Array.from(document.querySelectorAll(".otp-input"));
    inputs.forEach((inp, idx) => {
        inp.addEventListener("input", (e) => {
            const nums = e.target.value.replace(/\D/g, "");
            if (nums.length > 1) {
                nums.slice(0, 6).split("").forEach((c, i) => {
                    if (inputs[i]) inputs[i].value = c;
                });
                inputs[Math.min(nums.length, 5)].focus();
                return;
            }
            e.target.value = nums;
            if (nums && idx < 5) inputs[idx + 1].focus();
        });

        inp.addEventListener("keydown", (e) => {
            if (e.key === "Backspace" && !inp.value && idx > 0) {
                inputs[idx - 1].focus();
            }
        });

        inp.addEventListener("paste", (e) => {
            e.preventDefault();
            const colado = (e.clipboardData || window.clipboardData)
                .getData("text")
                .replace(/\D/g, "")
                .slice(0, 6);
            colado.split("").forEach((c, i) => {
                if (inputs[i]) inputs[i].value = c;
            });
            inputs[Math.min(colado.length, 5)].focus();
        });
    });
}

function obterCodigoOTP() {
    return Array.from(document.querySelectorAll(".otp-input"))
        .map((i) => i.value.trim())
        .join("");
}

function limparInputsOTP() {
    document.querySelectorAll(".otp-input").forEach((i) => {
        i.value = "";
    });
}

async function verificarStatusAdmin() {
    try {
        const res = await fetch(`/api/admin/status?_t=${Date.now()}`, { credentials: "same-origin" });
        const data = await res.json();
        if (res.ok && data.autenticado) {
            alternarTelas(true);
            await carregarUsuariosAdmin();
            return;
        }
    } catch (_) {}
    alternarTelas(false);
}

async function enviarLoginAdmin(e) {
    e.preventDefault();
    ocultarAlertaAuth();

    const email = document.getElementById("admin-email").value.trim();
    const senha = document.getElementById("admin-senha").value;
    const btn = document.getElementById("btn-admin-login");
    btn.disabled = true;
    btn.textContent = "⏳ Validando credenciais...";

    try {
        const res = await fetch("/api/admin/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify({ email, senha })
        });
        const data = await res.json();

        if (!res.ok || !data.sucesso) {
            mostrarAlertaAuth(data.erro || "Credenciais inválidas.", "error");
            return;
        }

        document.getElementById("form-admin-login").classList.add("hidden");
        document.getElementById("form-admin-2fa").classList.remove("hidden");
        document.getElementById("otp-info-text").innerHTML =
            `Digite o código de 6 dígitos enviado para <strong>${escapeHTML(data.email_mascarado)}</strong>:`;

        if (data.aviso_smtp) {
            mostrarAlertaAuth(data.aviso_smtp, "info");
        } else {
            mostrarAlertaAuth("Código 2FA enviado para o e-mail de administrador!", "success");
        }

        limparInputsOTP();
        const primeiro = document.querySelector(".otp-input");
        if (primeiro) primeiro.focus();
    } catch (_) {
        mostrarAlertaAuth("Erro de comunicação com o servidor.", "error");
    } finally {
        btn.disabled = false;
        btn.textContent = "Continuar para Verificação 2FA";
    }
}

async function verificar2FAAdmin(e) {
    e.preventDefault();
    ocultarAlertaAuth();

    const codigo = obterCodigoOTP();
    if (codigo.length !== 6) {
        mostrarAlertaAuth("Informe os 6 dígitos do código 2FA.", "error");
        return;
    }

    const btn = document.getElementById("btn-admin-verificar");
    btn.disabled = true;
    btn.textContent = "⏳ Verificando código...";

    try {
        const res = await fetch("/api/admin/verificar-2fa", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify({ codigo })
        });
        const data = await res.json();

        if (!res.ok || !data.sucesso) {
            mostrarAlertaAuth(data.erro || "Código 2FA inválido.", "error");
            return;
        }

        alternarTelas(true);
        await carregarUsuariosAdmin();
    } catch (_) {
        mostrarAlertaAuth("Erro de comunicação com o servidor.", "error");
    } finally {
        btn.disabled = false;
        btn.textContent = "🔐 Verificar Código e Entrar";
    }
}

async function reenviar2FAAdmin() {
    ocultarAlertaAuth();
    try {
        const res = await fetch("/api/admin/reenviar-2fa", {
            method: "POST",
            credentials: "same-origin"
        });
        const data = await res.json();
        if (!res.ok || !data.sucesso) {
            mostrarAlertaAuth(data.erro || "Não foi possível reenviar o código.", "error");
            return;
        }
        mostrarAlertaAuth(data.aviso_smtp || "Novo código 2FA enviado para o seu e-mail!", "success");
        limparInputsOTP();
    } catch (_) {
        mostrarAlertaAuth("Erro ao reenviar código 2FA.", "error");
    }
}

function mostrarAlertaPainel(texto, tipo = "success") {
    const el = document.getElementById("admin-panel-alert");
    if (!el) return;
    el.textContent = texto;
    el.className = `alert ${tipo}`;
    clearTimeout(window._timerAlertaAdmin);
    window._timerAlertaAdmin = setTimeout(() => {
        el.className = "alert hidden";
    }, 7000);
}

function atualizarSaudeSistema(sistema) {
    if (!sistema) return;
    const setPill = (id, texto, ok) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = texto;
        el.className = `health-pill ${ok ? "ok" : "warn"}`;
    };
    setPill("health-banco", `🗄️ Banco: ${sistema.banco}`, true);
    setPill("health-groq", `🤖 IA Groq: ${sistema.groq_ativo ? "Ativa" : "Fallback Local"}`, sistema.groq_ativo);
    setPill("health-telegram", `✈️ Telegram: ${sistema.telegram_ativo ? "Configurado" : "Inativo"}`, sistema.telegram_ativo);
    setPill("health-smtp", `📧 SMTP: ${sistema.smtp_ativo ? "Ativo" : "Modo Terminal"}`, sistema.smtp_ativo);
}

async function carregarUsuariosAdmin() {
    const tbody = document.getElementById("tbody-usuarios");
    if (tbody) {
        tbody.innerHTML = `<tr><td colspan="10" class="empty-row">Carregando usuários...</td></tr>`;
    }

    try {
        const res = await fetch(`/api/admin/usuarios?_t=${Date.now()}`, {
            credentials: "same-origin",
            cache: "no-store"
        });
        if (res.status === 401) {
            alternarTelas(false);
            return;
        }
        const data = await res.json();
        if (!data.sucesso) return;

        atualizarSaudeSistema(data.sistema);
        document.getElementById("topbar-admin-email").textContent = data.admin_email || "Administrador";
        document.getElementById("kpi-total-usuarios").textContent = data.resumo.total_usuarios;
        document.getElementById("kpi-2fa-ativo").textContent = data.resumo.total_2fa_ativo;
        document.getElementById("kpi-telegram").textContent = data.resumo.total_telegram_vinculado;
        document.getElementById("kpi-lancamentos").textContent = data.resumo.total_lancamentos;

        usuariosAdminCache = Array.isArray(data.usuarios) ? data.usuarios : [];
        renderizarTabelaUsuarios();
    } catch (_) {
        if (tbody) {
            tbody.innerHTML = `<tr><td colspan="10" class="empty-row">Erro ao carregar lista de usuários.</td></tr>`;
        }
    }
}

function obterUsuariosFiltrados() {
    const termo = (document.getElementById("busca-usuarios")?.value || "").trim().toLowerCase();
    const filtro = document.getElementById("filtro-status")?.value || "todos";

    return usuariosAdminCache.filter((u) => {
        if (filtro === "2fa_ok" && !u.status_2fa) return false;
        if (filtro === "2fa_pendente" && u.status_2fa) return false;
        if (filtro === "tg_ok" && !u.telegram_vinculado) return false;
        if (filtro === "tg_sem" && u.telegram_vinculado) return false;
        if (filtro === "senha_expirada" && !u.senha_expirada) return false;

        if (!termo) return true;
        const alvo = `${u.id} ${u.nome} ${u.email} ${u.telegram_username} ${u.telegram_chat_id}`.toLowerCase();
        return alvo.includes(termo);
    });
}

function renderizarTabelaUsuarios() {
    const tbody = document.getElementById("tbody-usuarios");
    const contador = document.getElementById("contador-resultados");
    const filtrados = obterUsuariosFiltrados();

    if (contador) {
        contador.textContent = `${filtrados.length} ${filtrados.length === 1 ? "registro" : "registros"}`;
    }

    if (!filtrados.length) {
        tbody.innerHTML = `<tr><td colspan="10" class="empty-row">Nenhum usuário encontrado para o filtro selecionado.</td></tr>`;
        return;
    }

    tbody.innerHTML = filtrados.map((u) => {
        const badge2fa = u.status_2fa
            ? `<span class="badge badge-ok">✅ Verificado</span>`
            : `<span class="badge badge-warn">⏳ Pendente</span>`;
        const badgeSenha = u.senha_expirada
            ? `<span class="badge badge-danger">🔑 Expirada</span>`
            : `<span class="badge badge-ok">Ativa</span>`;
        const tgUser = u.telegram_username
            ? `<span class="mono">${escapeHTML(u.telegram_username)}</span>`
            : `<span class="badge badge-muted">Não informado</span>`;
        const chatId = u.telegram_chat_id
            ? `<span class="mono">${escapeHTML(u.telegram_chat_id)}</span>`
            : `<span class="badge badge-muted">Não vinculado</span>`;

        const nomeEsc = escapeHTML(u.nome).replace(/'/g, "\\'");
        return `
            <tr>
                <td class="mono">#${u.id}</td>
                <td><strong>${escapeHTML(u.nome)}</strong></td>
                <td>${escapeHTML(u.email)}</td>
                <td>${tgUser}</td>
                <td>${chatId}</td>
                <td>${badge2fa}</td>
                <td>${badgeSenha}</td>
                <td class="mono">${escapeHTML(u.criado_em)}</td>
                <td class="text-right"><strong>${u.total_lancamentos}</strong> <span class="mono">(${u.total_transacoes} var / ${u.total_fixos} fix)</span></td>
                <td>
                    <div class="actions-group">
                        <button type="button" class="btn-act warn" title="Forçar nova verificação 2FA" onclick="acaoAdminUsuario(${u.id}, 'pendente-2fa', '${nomeEsc}')">🔐 2FA</button>
                        <button type="button" class="btn-act danger" title="Expirar senha e enviar link de redefinição" onclick="acaoAdminUsuario(${u.id}, 'expirar-senha', '${nomeEsc}')">🔑 Expirar</button>
                        <button type="button" class="btn-act" title="Desvincular Telegram" ${u.telegram_vinculado ? "" : "disabled"} onclick="acaoAdminUsuario(${u.id}, 'desvincular-telegram', '${nomeEsc}')">📵 TG</button>
                    </div>
                </td>
            </tr>
        `;
    }).join("");
}

async function acaoAdminUsuario(usuarioId, acao, nomeUsuario) {
    const mensagensConfirm = {
        "pendente-2fa": `Deixar o 2FA de "${nomeUsuario}" como PENDENTE? Ele precisará validar o código novamente.`,
        "expirar-senha": `Expirar a senha atual de "${nomeUsuario}" e enviar um link de redefinição para o e-mail dele?`,
        "desvincular-telegram": `Desvincular o Telegram de "${nomeUsuario}" e marcar o 2FA como pendente?`
    };
    if (!confirm(mensagensConfirm[acao] || "Confirmar ação?")) return;

    try {
        const res = await fetch(`/api/admin/usuarios/${usuarioId}/${acao}`, {
            method: "POST",
            credentials: "same-origin"
        });
        if (res.status === 401) {
            alternarTelas(false);
            return;
        }
        const data = await res.json();
        if (!res.ok || !data.sucesso) {
            mostrarAlertaPainel(data.erro || "Não foi possível concluir a ação.", "error");
            return;
        }
        const msgExtra = data.aviso_smtp ? ` (${data.aviso_smtp})` : "";
        mostrarAlertaPainel(`${data.mensagem}${msgExtra}`, "success");
        await carregarUsuariosAdmin();
    } catch (_) {
        mostrarAlertaPainel("Erro de comunicação ao executar ação administrativa.", "error");
    }
}

function exportarCSVUsuarios() {
    const lista = obterUsuariosFiltrados();
    if (!lista.length) return;
    const cabecalho = ["ID", "Nome", "Email", "Telegram", "Chat_ID", "Status_2FA", "Data_Cadastro", "Transacoes_Variaveis", "Itens_Fixos", "Total_Lancamentos"];
    const linhas = lista.map((u) => [
        u.id,
        `"${String(u.nome).replace(/"/g, '""')}"`,
        `"${String(u.email).replace(/"/g, '""')}"`,
        `"${String(u.telegram_username || "").replace(/"/g, '""')}"`,
        `"${String(u.telegram_chat_id || "").replace(/"/g, '""')}"`,
        u.status_2fa ? "Verificado" : "Pendente",
        `"${u.criado_em}"`,
        u.total_transacoes,
        u.total_fixos,
        u.total_lancamentos
    ].join(";"));

    const csv = "\uFEFF" + [cabecalho.join(";"), ...linhas].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `usuarios_financecontrol_admin_${Date.now()}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

async function logoutAdmin() {
    try {
        await fetch("/api/admin/logout", { method: "POST", credentials: "same-origin" });
    } catch (_) {}
    document.getElementById("form-admin-2fa").classList.add("hidden");
    document.getElementById("form-admin-login").classList.remove("hidden");
    document.getElementById("admin-senha").value = "";
    limparInputsOTP();
    ocultarAlertaAuth();
    alternarTelas(false);
}

document.addEventListener("DOMContentLoaded", () => {
    configurarInputsOTP();
    verificarStatusAdmin();

    document.getElementById("form-admin-login").addEventListener("submit", enviarLoginAdmin);
    document.getElementById("form-admin-2fa").addEventListener("submit", verificar2FAAdmin);
    document.getElementById("btn-reenviar-2fa").addEventListener("click", reenviar2FAAdmin);
    document.getElementById("btn-voltar-login").addEventListener("click", () => {
        document.getElementById("form-admin-2fa").classList.add("hidden");
        document.getElementById("form-admin-login").classList.remove("hidden");
        ocultarAlertaAuth();
    });
    document.getElementById("btn-atualizar-admin").addEventListener("click", carregarUsuariosAdmin);
    document.getElementById("btn-exportar-csv").addEventListener("click", exportarCSVUsuarios);
    document.getElementById("btn-logout-admin").addEventListener("click", logoutAdmin);
    document.getElementById("busca-usuarios").addEventListener("input", renderizarTabelaUsuarios);
    document.getElementById("filtro-status").addEventListener("change", renderizarTabelaUsuarios);
});
