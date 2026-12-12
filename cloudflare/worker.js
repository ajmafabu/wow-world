/**
 * Wow World "doorbell" - Cloudflare Worker
 *
 * What it does:
 *  1. Every day at 8:30 PM India time (cron "0 15 * * *" in UTC) it starts the
 *     GitHub workflow "make videos" (autobot.yml) for tomorrow's 3 Shorts.
 *  2. When you tap Approve / Reject in Telegram, Telegram calls /telegram here,
 *     and this Worker starts the GitHub workflow "check approvals" (approver.yml).
 *  3. /setup?key=YOUR_TG_SECRET  -> connects Telegram to this Worker (run once).
 *  4. /run?key=YOUR_TG_SECRET    -> starts "make videos" now (for testing).
 *  5. Send /id to the bot in Telegram -> it replies with your chat ID.
 *
 * Worker secrets/variables needed:
 *  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, GITHUB_TOKEN, GITHUB_REPO, TG_SECRET
 */

const TAP_PATTERN = /^(a\|[\w-]{11}\|\d{8}T\d{4}|r\|[\w-]{11})$/;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/telegram" && request.method === "POST") {
      return handleTelegram(request, env);
    }

    if (url.pathname === "/setup") {
      if (url.searchParams.get("key") !== env.TG_SECRET) {
        return new Response("Wrong key", { status: 403 });
      }
      const result = await tg(env, "setWebhook", {
        url: `${url.origin}/telegram`,
        secret_token: env.TG_SECRET,
        allowed_updates: ["callback_query", "message"],
        drop_pending_updates: true,
      });
      return json(result);
    }

    if (url.pathname === "/run") {
      if (url.searchParams.get("key") !== env.TG_SECRET) {
        return new Response("Wrong key", { status: 403 });
      }
      const mode = url.searchParams.get("mode") || "tomorrow";
      const only = url.searchParams.get("only") || "";
      const result = await dispatch(env, "autobot.yml", { mode, only });
      return json(result);
    }

    return new Response("Wow World doorbell is running 🔔");
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(
      (async () => {
        const result = await dispatch(env, "autobot.yml", { mode: "tomorrow", only: "" });
        if (!result.ok) {
          await sendText(env, `⚠️ Wow World: could not start "make videos" (GitHub ${result.status}).\n${result.text}`);
        }
      })()
    );
  },
};

async function handleTelegram(request, env) {
  // Only accept calls that really come from Telegram
  if (request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.TG_SECRET) {
    return new Response("Forbidden", { status: 403 });
  }
  const update = await request.json();

  // Button taps
  const cq = update.callback_query;
  if (cq) {
    const chatId = String(cq.message?.chat?.id ?? "");
    if (chatId !== String(env.TELEGRAM_CHAT_ID)) {
      await tg(env, "answerCallbackQuery", { callback_query_id: cq.id, text: "Not allowed" });
      return new Response("ok");
    }
    const data = cq.data || "";
    if (!TAP_PATTERN.test(data)) {
      await tg(env, "answerCallbackQuery", { callback_query_id: cq.id, text: "Unknown button" });
      return new Response("ok");
    }
    const result = await dispatch(env, "approver.yml", { tap: data });
    const approving = data.startsWith("a|");
    await tg(env, "answerCallbackQuery", {
      callback_query_id: cq.id,
      text: result.ok ? (approving ? "Approving… ✅" : "Rejecting… ❌") : "Failed to start GitHub ⚠️",
    });
    if (result.ok) {
      // Remove the buttons so it can't be tapped twice
      await tg(env, "editMessageReplyMarkup", {
        chat_id: cq.message.chat.id,
        message_id: cq.message.message_id,
        reply_markup: { inline_keyboard: [] },
      });
    } else {
      await sendText(env, `⚠️ Could not start "check approvals" (GitHub ${result.status}).\n${result.text}`);
    }
    return new Response("ok");
  }

  // Text commands
  const msg = update.message;
  if (msg?.text?.trim() === "/id") {
    await tg(env, "sendMessage", { chat_id: msg.chat.id, text: `Your chat ID is: ${msg.chat.id}` });
  }
  return new Response("ok");
}

async function dispatch(env, workflow, inputs) {
  const r = await fetch(
    `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "wow-world-doorbell",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref: "main", inputs }),
    }
  );
  return { ok: r.status === 204, status: r.status, text: r.status === 204 ? "" : (await r.text()).slice(0, 300) };
}

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json();
}

async function sendText(env, text) {
  return tg(env, "sendMessage", { chat_id: env.TELEGRAM_CHAT_ID, text: text.slice(0, 4000) });
}

function json(obj) {
  return new Response(JSON.stringify(obj, null, 2), { headers: { "Content-Type": "application/json" } });
}
