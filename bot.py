import os
import re
from collections import deque
from io import BytesIO

import requests
import telebot

from delivery import delivery_destination, send_file
from helpers.logger import logger
from send_to_kindle import TELEBOT_KEY


bot = telebot.TeleBot(TELEBOT_KEY, threaded=False)
_recent_updates = deque(maxlen=1000)


def handler(event, context):
    if event == {"action": "configure_webhook"}:
        return set_webhook()
    if "httpMethod" in event:
        # During cutover the previous proxy stage can still receive requests.
        # Let Telegram redeliver these once the async integration is active.
        return {"statusCode": 503 if event["httpMethod"] == "POST" else 405, "body": ""}
    update = event.get("telegram_update")
    if not isinstance(update, dict) or type(update.get("update_id")) is not int:
        return
    update_id = update["update_id"]
    if update_id in _recent_updates:
        return
    _recent_updates.append(update_id)
    logger.info("Processing Telegram update %s", update_id)
    bot.process_new_updates([telebot.types.Update.de_json(update)])


@bot.message_handler(commands=["start"])
def start(message):
    bot.reply_to(message, "Send me an article link, an EPUB, or a .txt file.")


@bot.message_handler(func=lambda message: True, content_types=["text", "photo", "document"])
def process_message(message):
    bot.reply_to(message, "Request accepted. Processing started.", allow_sending_without_reply=True)
    username = message.from_user.username
    destination = delivery_destination(username)
    if destination == "Kindle":
        destination = "your Kindle email address"
    if message.content_type == "document":
        document = message.document
        filename = document.file_name if document else None
        if not filename or not filename.lower().endswith((".epub", ".txt")):
            logger.info("Skipping unsupported document")
            return
        try:
            file_info = bot.get_file(document.file_id)
            content = bot.download_file(file_info.file_path)
        except Exception:
            logger.exception("Could not download the Telegram document")
            return
        if not send_file(BytesIO(content), filename, username):
            return
        filenames = [filename]
    else:
        links = extract_links(message.text or message.caption or "", message.entities or message.caption_entities)
        if not links:
            return

        from html_parser import HTMLParser

        filenames = []
        for link in links:
            try:
                article = HTMLParser(link)
                article.generate_kindle_html()
                if send_file(article.kindle_html, article.filename, username):
                    filenames.append(article.filename)
            except Exception:
                logger.exception("Could not process article")
        if len(filenames) != len(links):
            logger.warning("Delivered %d of %d articles", len(filenames), len(links))
            return

    names = ", ".join(f"“{name}”" for name in filenames[:3])
    if len(filenames) > 3:
        names += f" and {len(filenames) - 3} more"
    bot.reply_to(message, f"Sent {names} to {destination}.", allow_sending_without_reply=True)


def extract_links(message_text, entities) -> list[str]:
    links = set()

    # 1. Use Telegram entities
    for entity in entities or []:
        if entity.type == "url":
            beginning = entity.offset
            end = beginning + entity.length
            links.add(message_text[beginning:end])
        elif entity.type == "text_link" and entity.url:
            links.add(entity.url)

    # 2. always add regex matches (deduplicated by set)
    regex_links = re.findall(r'https?://[^\s<>"\]\)]+', message_text or "")
    links.update(regex_links)

    # 3. Filter out local/internal addresses
    forbidden_patterns = ("127.0.0.1", "localhost", "169.254.169.254")
    safe_links = [l for l in links if not any(host in l for host in forbidden_patterns)]

    return safe_links


def set_webhook():
    webhook_url = os.environ["WEBHOOK_URL"]
    get_info_url = f"https://api.telegram.org/bot{TELEBOT_KEY}/getWebhookInfo"
    set_url = f"https://api.telegram.org/bot{TELEBOT_KEY}/setWebhook"
    try:
        info = requests.get(get_info_url, timeout=10)
        info.raise_for_status()
        data = info.json()
        if data.get("ok") and data["result"].get("url") == webhook_url:
            return
        resp = requests.post(set_url, data={"url": webhook_url}, timeout=10)
        resp.raise_for_status()
        if not resp.json().get("ok"):
            raise RuntimeError("Telegram declined webhook registration")
    except requests.RequestException:
        raise RuntimeError("Unable to configure Telegram webhook") from None


if os.environ.get("POOLING", "false").lower() == "true":
    logger.info("Starting bot in polling mode")
    bot.polling(interval=3)
