import boto3
import logging
from src.config.config import config


class EmailService:
    def __init__(self):
        self.source_email = config.get("SES_SOURCE_EMAIL")
        self.ses_client = boto3.client(
            "ses", region_name=config.get("AWS_REGION", "ca-central-1")
        )
        self.logger = logging.getLogger(__name__)

    def send_email(self, to_address, subject, body_text, body_html=None):
        """Send a transactional email via AWS SES.

        Args:
            to_address (str): Recipient email address.
            subject (str): Email subject line.
            body_text (str): Plain-text body.
            body_html (str, optional): HTML body; falls back to body_text if omitted.
        Returns:
            dict: {"success": bool, "message_id": str} or {"success": False, "error": str}
        """
        body = {"Text": {"Data": body_text, "Charset": "UTF-8"}}
        if body_html:
            body["Html"] = {"Data": body_html, "Charset": "UTF-8"}

        try:
            response = self.ses_client.send_email(
                Source=self.source_email,
                Destination={"ToAddresses": [to_address]},
                Message={
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": body,
                },
            )
            message_id = response.get("MessageId")
            self.logger.info(f"Email sent to {to_address}: {message_id}")
            return {"success": True, "message_id": message_id}
        except Exception as e:
            self.logger.error(f"Failed to send email to {to_address}: {e}")
            return {"success": False, "error": str(e)}
