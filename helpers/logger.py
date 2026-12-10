import logging


# Lambda installs its own root handler. basicConfig supplies one for local runs.
logging.basicConfig(format="%(asctime)s - %(levelname)s - %(name)s - %(message)s")
logger = logging.getLogger("SEND_TO_KINDLE_BOT")
logger.setLevel(logging.INFO)
