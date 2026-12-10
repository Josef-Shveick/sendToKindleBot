from helpers.logger import logger
import telebot
from fastapi import FastAPI, HTTPException, Request
from mangum import Mangum
from io import BytesIO
import requests
import os
import re
import json
from collections import deque
from functools import cache

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from send_to_kindle import TELEBOT_KEY
from delivery import delivery_destination, send_file

# --- BOT & FASTAPI INIT ---
bot = telebot.TeleBot(TELEBOT_KEY, threaded=False)
app = FastAPI()
http_handler = Mangum(app, lifespan="off")

# --- GLOBAL FLAGS ---
POOLING = os.environ.get("POOLING", "false").lower() == "true"
_accepted_updates = deque(maxlen=1000)


@cache
def lambda_client():
    return boto3.client("lambda", config=Config(
        connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 1},
    ))


def process_update(event, context):
    logger.info("Processing update %s", event["update_id"])
    bot.process_new_updates([telebot.types.Update.de_json(event)])


def handler(event, context):
    if event == {"action": "configure_webhook"}:
        return set_webhook()
    if "requestPayload" in event and "condition" in event.get("requestContext", {}):
        # Lambda invokes this destination after the worker has already stopped.
        update = event["requestPayload"]
        condition = event["requestContext"]["condition"]
        logger.warning("Worker dropped update %s (%s)", update["update_id"], condition)
        message = update.get("message")
        if message:
            error = event.get("responsePayload")
            error = error if isinstance(error, dict) else {}
            timed_out = (error.get("errorType") == "Sandbox.Timedout"
                         or "task timed out" in str(error.get("errorMessage", "")).lower())
            if condition == "EventAgeExceeded":
                reason = "The job expired before it could finish."
            elif timed_out:
                reason = "Processing exceeded the 60-second limit."
            else:
                reason = "Processing failed."
            bot.send_message(
                message["chat"]["id"],
                f"{reason} Job dropped. Check your destination before resending.",
                reply_to_message_id=message["message_id"], allow_sending_without_reply=True,
            )
        return
    return http_handler(event, context)


# --- BOT HANDLERS (always registered) ---

@bot.message_handler(commands=['start'])
def start(message):
    logger.info("Triggering start reply")
    username = message.from_user.username
    bot.reply_to(message, f"Yo, {username}! What's up?")


# unified handler to avoid missing content types
@bot.message_handler(func=lambda m: True, content_types=[
    "text", "photo", "document"
])
def process_message(message):

    logger.info("Received message")
    logger.info(f"Content type: {message.content_type}")

    username = message.from_user.username

    # -----------------------------
    # DOCUMENT HANDLING (.epub)
    # -----------------------------
    if message.content_type == "document":
        logger.info("Received document")

        file = message.document
        if not file:
            logger.warning("Document content_type but document is None")
            bot.send_message(message.chat.id, "Failed to process message content")
            return

        file_name = file.file_name
        logger.info(f"Document name: {file_name}")

        if not file_name.endswith((".epub", ".txt")):
            bot.send_message(message.chat.id,
                             "Unsupported file format. Only .epub and .txt files accepted")
            return

        try:
            file_info = bot.get_file(file.file_id)
            downloaded_file = bot.download_file(file_info.file_path)
            file_buffer = BytesIO(downloaded_file)
        except Exception as e:
            logger.error(f"Error downloading file: {e}", exc_info=True)
            bot.send_message(message.chat.id,
                             f"Error downloading file: {str(e)}")
            return

        destination = delivery_destination(username)
        file_sent = send_file(file_buffer, file_name, username)
        if file_sent:
            bot.send_message(message.chat.id,
                             f"{file_name} sent to {username} {destination} successfully.")
        else:
            bot.send_message(message.chat.id,
                             f"Failed to send {file_name} to {username} {destination}.")
        return


    # ------------------------------------
    # TEXT / PHOTO CAPTION LINK HANDLING
    # ------------------------------------
    message_text = message.text or message.caption or ""
    entities = message.entities or message.caption_entities or []

    links = extract_links(message_text, entities)

    if links:
        from html_parser import HTMLParser

        logger.info(f"Links found: {links}")
        destination = delivery_destination(username)
        sent = 0
        for link in links:
            try:
                article = HTMLParser(link)
                article.generate_kindle_html()
                if send_file(article.kindle_html, article.filename, username):
                    sent += 1
            except Exception:
                logger.exception("Error processing link %s", link)

        if len(links) == 1:
            result = f"Article sent to {destination}." if sent else f"Failed to send the article to {destination}."
        else:
            result = f"Sent {sent} of {len(links)} articles to {destination}."
        bot.reply_to(message, result, allow_sending_without_reply=True)
        return

    # ------------------------------------
    # FALLBACK
    # ------------------------------------
    bot.send_message(message.chat.id, "No file or links found in the message.")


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


# --- WEBHOOK SETUP (for AWS Lambda) ---
if not POOLING:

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


    @app.post("/SendToKindleBot")
    async def telegram_webhook(request: Request):
        try:
            json_data = await request.json()
        except ValueError as exc:
            raise HTTPException(400, "Invalid JSON") from exc
        if not isinstance(json_data, dict) or type(json_data.get("update_id")) is not int:
            raise HTTPException(400, "Expected a Telegram update ID")

        message = json_data.get("message") or {}
        if not any(field in message for field in ("text", "photo", "document")):
            return {"ok": True}
        update_id = json_data["update_id"]
        if update_id in _accepted_updates:
            return {"ok": True}
        # A lost Invoke response can still mean AWS accepted the job.
        _accepted_updates.append(update_id)
        try:
            lambda_client().invoke(
                FunctionName=os.environ["WORKER_FUNCTION_NAME"],
                InvocationType="Event",
                Payload=json.dumps(json_data, ensure_ascii=False).encode("utf-8"),
            )
        except (BotoCoreError, ClientError):
            logger.exception("Could not confirm dispatch of update %s", update_id)
            # A 2xx webhook response can itself carry a Telegram sendMessage.
            # This ends redelivery even when the worker cannot be reached.
            text = "Could not confirm the job started. Check your destination before resending."
        else:
            logger.info("Dispatched update %s", update_id)
            text = "Request Accepted."
        return {
            "method": "sendMessage", "chat_id": message["chat"]["id"], "text": text,
            "reply_parameters": {"message_id": message["message_id"], "allow_sending_without_reply": True},
        }


# --- LOCAL POLLING (for dev) ---
if POOLING:
    logger.info("Starting bot in polling mode...")
    bot.polling(interval=3)
