function escapeHtml(value) {
    return String(value ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

async function loadData() {
    try {
        const res = await fetch("./data.json", { cache: "no-store" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
    } catch {
        return null;
    }
}

function renderPlatformVersions(tool) {
    const labels = { "macos-arm64": "macOS", "windows-x64": "Windows" };
    const rows = Object.entries(labels).map(([platform, label]) => {
        const version = tool.currentVersions?.[platform] ??
            (tool.platforms?.includes(platform) ? tool.currentVersion : null);
        const value = version ? `v${escapeHtml(version)}` : "Not configured";
        return `<dt>${label}</dt><dd><code class="version-code">${value}</code></dd>`;
    });
    return `<dl class="platform-versions">${rows.join("")}</dl>`;
}

function renderTable(data) {
    const tbody = document.getElementById("cli-tbody");
    const tools = Array.isArray(data?.tools) ? data.tools : [];

    if (tools.length === 0) {
        tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">No CLI tools configured yet.</td></tr>';
        return;
    }

    let upToDateCount = 0;
    let outdatedCount = 0;

    tbody.innerHTML = tools
        .map((tool) => {
            const outdated = Boolean(tool.updateAvailable);
            if (outdated) {
                outdatedCount += 1;
            } else {
                upToDateCount += 1;
            }

            const badgeClass = outdated ? "outdated" : "up-to-date";
            const badgeText = outdated ? "Update Available" : "Up to Date";
            const officialUrl = escapeHtml(tool.officialUrl || "#");

            return `<tr>
                <th scope="row">
                    <span class="tool-id">${escapeHtml(tool.id)}</span>
                    <span class="tool-name">${escapeHtml(tool.name)}</span>
                </th>
                <td>${renderPlatformVersions(tool)}</td>
                <td><code class="version-code">v${escapeHtml(tool.latestVersion)}</code></td>
                <td><span class="badge ${badgeClass}">${badgeText}</span></td>
                <td><a class="official-link" href="${officialUrl}" target="_blank" rel="noopener noreferrer">${escapeHtml(tool.name)} ↗</a></td>
            </tr>`;
        })
        .join("");

    document.getElementById("stat-up-to-date").textContent = String(upToDateCount);
    document.getElementById("stat-outdated").textContent = String(outdatedCount);

    if (data?.checkedAt) {
        const dt = new Date(data.checkedAt);
        document.getElementById("checked-at").textContent = Number.isNaN(dt.getTime())
            ? `Checked: ${data.checkedAt}`
            : `Checked: ${dt.toISOString().slice(0, 10)}`;
    }
}

async function init() {
    const data = await loadData();
    if (!data) {
        const tbody = document.getElementById("cli-tbody");
        tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Failed to load ./data.json</td></tr>';
        return;
    }
    renderTable(data);
}

init();
