// Polymarket Skim Bot — Dashboard JavaScript

(function() {
    "use strict";

    // --- Tab navigation ---
    document.querySelectorAll(".tab").forEach(function(tab) {
        tab.addEventListener("click", function() {
            document.querySelectorAll(".tab").forEach(function(t) { t.classList.remove("active"); });
            document.querySelectorAll(".tab-content").forEach(function(c) { c.classList.remove("active"); });
            tab.classList.add("active");
            var target = document.getElementById("tab-" + tab.dataset.tab);
            if (target) target.classList.add("active");
        });
    });

    // --- API helpers ---
    function apiGet(path) {
        return fetch(path).then(function(r) {
            if (!r.ok) throw new Error("HTTP " + r.status);
            return r.json();
        });
    }

    function apiPost(path, body) {
        return fetch(path, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(body)
        }).then(function(r) {
            if (!r.ok) throw new Error("HTTP " + r.status);
            return r.json();
        });
    }

    // --- Escape HTML to prevent XSS ---
    function esc(str) {
        if (typeof str !== "string") str = String(str);
        var div = document.createElement("div");
        div.appendChild(document.createTextNode(str));
        return div.innerHTML;
    }

    // --- Confidence tier class ---
    function confClass(prob) {
        if (prob >= 0.95) return "conf-high";
        if (prob >= 0.90) return "conf-mid";
        return "conf-low";
    }

    // --- Format probability ---
    function fmtProb(p) {
        return (p * 100).toFixed(1) + "%";
    }

    function fmtUsd(v) {
        return "$" + Number(v).toFixed(2);
    }

    // --- Markets tab ---
    function loadMarkets() {
        apiGet("/api/markets").then(function(data) {
            var tbody = document.getElementById("markets-body");
            var markets = data.markets || [];
            if (markets.length === 0) {
                tbody.innerHTML = '<tr><td colspan="8" class="empty">No qualifying markets found.</td></tr>';
                return;
            }
            var html = "";
            markets.forEach(function(m) {
                html += "<tr>";
                html += "<td>" + esc(m.question).substring(0, 60) + "</td>";
                html += "<td>" + esc(m.end_date).substring(0, 16) + "</td>";
                html += '<td class="' + confClass(m.yes_probability) + '">' + fmtProb(m.yes_probability) + "</td>";
                html += '<td class="' + confClass(m.no_probability) + '">' + fmtProb(m.no_probability) + "</td>";
                html += '<td class="' + confClass(m.probability) + '">' + fmtProb(m.probability) + "</td>";
                html += "<td><strong>" + esc(m.recommended_side) + "</strong></td>";
                html += "<td>" + fmtUsd(m.estimated_profit) + "</td>";
                html += "<td>" + (m.spread * 100).toFixed(2) + "%</td>";
                html += "</tr>";
            });
            tbody.innerHTML = html;
        }).catch(function(e) {
            console.error("Failed to load markets:", e);
        });
    }

    // --- Pending trades ---
    function loadPendingTrades() {
        apiGet("/api/trades/pending").then(function(data) {
            var container = document.getElementById("pending-trades");
            var trades = data.trades || [];
            if (trades.length === 0) {
                container.innerHTML = '<p class="empty">No pending trades.</p>';
                return;
            }
            var html = "";
            trades.forEach(function(t) {
                html += '<div class="trade-card" data-id="' + esc(t.trade_id) + '">';
                html += '<div class="trade-card-header">';
                html += "<strong>" + esc(t.question).substring(0, 60) + "</strong>";
                html += '<span class="badge badge-yellow">PENDING</span>';
                html += "</div>";
                html += '<div class="trade-card-details">';
                html += "<div><label>Side</label>" + esc(t.side) + "</div>";
                html += "<div><label>Price</label>" + fmtUsd(t.price) + "</div>";
                html += "<div><label>Probability</label>" + fmtProb(t.probability) + "</div>";
                html += "<div><label>Est. Profit</label>" + fmtUsd(t.estimated_profit) + "</div>";
                html += "</div>";
                html += '<div class="trade-card-actions">';
                html += '<input type="range" min="1" max="20" value="' + Math.min(t.size, 20) + '" class="size-slider" data-id="' + esc(t.trade_id) + '">';
                html += '<span class="size-display">' + fmtUsd(t.size) + '</span>';
                html += '<button class="btn btn-approve" onclick="approveTrade(\'' + esc(t.trade_id) + '\', this)">Approve</button>';
                html += '<button class="btn btn-reject" onclick="rejectTrade(\'' + esc(t.trade_id) + '\')">Reject</button>';
                html += "</div></div>";
            });
            container.innerHTML = html;

            // Attach slider events
            container.querySelectorAll(".size-slider").forEach(function(slider) {
                slider.addEventListener("input", function() {
                    var display = slider.parentNode.querySelector(".size-display");
                    display.textContent = fmtUsd(slider.value);
                });
            });
        }).catch(function(e) {
            console.error("Failed to load pending trades:", e);
        });
    }

    // --- Global trade actions ---
    window.approveTrade = function(tradeId, btn) {
        var card = btn.closest(".trade-card");
        var slider = card.querySelector(".size-slider");
        var betSize = slider ? parseFloat(slider.value) : 10;
        apiPost("/api/trades/approve", {trade_id: tradeId, bet_size: Math.min(betSize, 20)}).then(function() {
            loadPendingTrades();
            loadTradeHistory();
            loadPositions();
        }).catch(function(e) {
            alert("Failed to approve trade: " + e.message);
        });
    };

    window.rejectTrade = function(tradeId) {
        apiPost("/api/trades/reject", {trade_id: tradeId}).then(function() {
            loadPendingTrades();
            loadTradeHistory();
        }).catch(function(e) {
            alert("Failed to reject trade: " + e.message);
        });
    };

    // --- Trade history ---
    function loadTradeHistory() {
        apiGet("/api/trades/history").then(function(data) {
            var tbody = document.getElementById("history-body");
            var trades = data.trades || [];
            if (trades.length === 0) {
                tbody.innerHTML = '<tr><td colspan="8" class="empty">No trade history.</td></tr>';
                return;
            }
            var html = "";
            trades.slice().reverse().forEach(function(t) {
                html += "<tr>";
                html += "<td>" + esc(t.trade_id) + "</td>";
                html += "<td>" + esc(t.created_at || "").substring(0, 19) + "</td>";
                html += "<td>" + esc(t.question || "").substring(0, 40) + "</td>";
                html += "<td>" + esc(t.side) + "</td>";
                html += "<td>" + fmtUsd(t.price) + "</td>";
                html += "<td>" + Number(t.size).toFixed(1) + "</td>";
                html += "<td>" + fmtUsd(t.cost) + "</td>";
                html += "<td>" + esc(t.status) + "</td>";
                html += "</tr>";
            });
            tbody.innerHTML = html;
        }).catch(function(e) {
            console.error("Failed to load trade history:", e);
        });
    }

    // --- Positions ---
    function loadPositions() {
        apiGet("/api/positions").then(function(data) {
            var summary = data.summary || {};
            document.getElementById("open-count").textContent = summary.open_positions || 0;
            document.getElementById("total-invested").textContent = fmtUsd(summary.total_invested || 0);

            var uPnl = summary.unrealized_pnl || 0;
            var rPnl = summary.realized_pnl || 0;
            var uEl = document.getElementById("unrealized-pnl");
            var rEl = document.getElementById("realized-pnl");
            uEl.textContent = fmtUsd(uPnl);
            uEl.className = "card-value " + (uPnl >= 0 ? "pnl-pos" : "pnl-neg");
            rEl.textContent = fmtUsd(rPnl);
            rEl.className = "card-value " + (rPnl >= 0 ? "pnl-pos" : "pnl-neg");
            document.getElementById("win-rate").textContent = ((summary.win_rate || 0) * 100).toFixed(0) + "%";

            var tbody = document.getElementById("positions-body");
            var positions = data.positions || [];
            if (positions.length === 0) {
                tbody.innerHTML = '<tr><td colspan="7" class="empty">No positions.</td></tr>';
                return;
            }
            var html = "";
            positions.forEach(function(p) {
                var pnl = p.status === "open" ? p.unrealized_pnl : p.realized_pnl;
                html += "<tr>";
                html += "<td>" + esc(p.question || "").substring(0, 40) + "</td>";
                html += "<td>" + esc(p.side) + "</td>";
                html += "<td>" + Number(p.size).toFixed(1) + "</td>";
                html += "<td>" + fmtUsd(p.avg_price) + "</td>";
                html += "<td>" + fmtUsd(p.current_price) + "</td>";
                html += '<td class="' + (pnl >= 0 ? "pnl-pos" : "pnl-neg") + '">' + fmtUsd(pnl) + "</td>";
                html += "<td>" + esc(p.status) + "</td>";
                html += "</tr>";
            });
            tbody.innerHTML = html;
        }).catch(function(e) {
            console.error("Failed to load positions:", e);
        });
    }

    // --- Status bar ---
    function loadStatus() {
        apiGet("/api/status").then(function(data) {
            var ex = data.executor || {};
            var modeBadge = document.getElementById("mode-badge");
            if (ex.dry_run) {
                modeBadge.textContent = "DRY RUN";
                modeBadge.className = "badge badge-yellow";
            } else {
                modeBadge.textContent = "LIVE";
                modeBadge.className = "badge badge-red";
            }

            var apiStatus = document.getElementById("api-status");
            if (ex.api_connected) {
                apiStatus.textContent = "Connected";
                apiStatus.className = "badge badge-green";
            } else {
                apiStatus.textContent = "Read-Only";
                apiStatus.className = "badge badge-yellow";
            }

            document.getElementById("daily-loss").textContent =
                "Daily Loss: " + fmtUsd(ex.daily_loss) + " / " + fmtUsd(ex.daily_loss_limit);

            // Update settings form with current values
            var settings = data.settings || {};
            document.getElementById("s-threshold").value = Math.round((settings.probability_threshold || 0.85) * 100);
            document.getElementById("s-bet-size").value = settings.max_bet_size || 10;
            document.getElementById("s-daily-limit").value = settings.daily_loss_limit || 50;
            document.getElementById("s-interval").value = settings.scan_interval || 60;
        }).catch(function() {
            document.getElementById("api-status").textContent = "Error";
            document.getElementById("api-status").className = "badge badge-red";
        });
    }

    // --- Scan button ---
    document.getElementById("btn-scan").addEventListener("click", function() {
        var btn = this;
        btn.disabled = true;
        btn.textContent = "Scanning...";
        apiPost("/api/scan/trigger", {}).then(function() {
            loadMarkets();
            loadPendingTrades();
        }).catch(function(e) {
            alert("Scan failed: " + e.message);
        }).finally(function() {
            btn.disabled = false;
            btn.textContent = "Scan Now";
        });
    });

    // --- Settings form ---
    document.getElementById("settings-form").addEventListener("submit", function(e) {
        e.preventDefault();
        var msg = document.getElementById("settings-msg");
        var betSize = parseInt(document.getElementById("s-bet-size").value);
        if (betSize > 20) betSize = 20; // enforce client-side too

        apiPost("/api/settings", {
            probability_threshold: parseInt(document.getElementById("s-threshold").value) / 100,
            max_bet_size: betSize,
            daily_loss_limit: parseInt(document.getElementById("s-daily-limit").value),
            scan_interval: parseInt(document.getElementById("s-interval").value)
        }).then(function() {
            msg.textContent = "Settings saved.";
            msg.className = "msg msg-ok";
            loadStatus();
        }).catch(function() {
            msg.textContent = "Failed to save settings.";
            msg.className = "msg msg-err";
        });
    });

    // --- Initial load & polling ---
    function refreshAll() {
        loadMarkets();
        loadPendingTrades();
        loadTradeHistory();
        loadPositions();
        loadStatus();
    }

    refreshAll();
    setInterval(refreshAll, 15000); // refresh every 15 seconds
})();
