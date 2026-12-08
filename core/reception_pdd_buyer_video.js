function isBuyerVideo(row) {
    if (row?.type !== 14 || row.template_name != null || row.from?.role !== "user" ||
        ["is_aut", "manual_reply", "no_unreply_hint"].some(k => k in row && row[k] !== 0) ||
        ("conv_silent" in row && row.conv_silent !== false) ||
        !Number.isFinite(row.info?.duration) || row.info.duration <= 0 ||
        typeof row.info?.preview?.url !== "string" || !row.info.preview.url ||
        typeof row.content !== "string" || row.content.length > 8192 ||
        /[\x00-\x20\x7f\\]/.test(row.content)) return false;
    try {
        const url = new URL(row.content);
        return url.protocol === "https:" && /^video\d*\.yangkeduo\.com$/.test(url.hostname) &&
            !url.username && !url.password && !url.port && !url.hash && /\.mp4$/i.test(url.pathname);
    } catch (_) { return false; }
}
