from __future__ import annotations

from app import wa_parser


def test_extract_text_single_change():
    p = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messages": [
                                {
                                    "from": "33612345678",
                                    "id": "m1",
                                    "type": "text",
                                    "text": {"body": "hello"},
                                }
                            ]
                        },
                    }
                ]
            }
        ],
    }
    assert wa_parser.extract_text_message(p) == ("33612345678", "hello", "m1")


def test_extract_text_second_change_when_first_empty():
    p = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {"field": "messages", "value": {"messages": []}},
                    {
                        "field": "messages",
                        "value": {
                            "messages": [
                                {
                                    "from": "33699999999",
                                    "id": "m2",
                                    "type": "text",
                                    "text": {"body": "deuxième"},
                                }
                            ]
                        },
                    },
                ]
            }
        ],
    }
    assert wa_parser.extract_text_message(p) == ("33699999999", "deuxième", "m2")


def test_status_only_describe():
    p = {
        "object": "whatsapp_business_account",
        "entry": [
            {"changes": [{"field": "messages", "value": {"statuses": [{"id": "x"}]}}]}
        ],
    }
    assert wa_parser.extract_text_message(p) is None
    s = wa_parser.describe_webhook_skip(p)
    assert "statuses=1" in s
    assert "messages=0" in s


def test_iter_status_events_delivered():
    p = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "statuses": [
                                {
                                    "id": "wamid.abc",
                                    "status": "delivered",
                                    "recipient_id": "33612345678",
                                }
                            ]
                        }
                    }
                ]
            }
        ],
    }
    ev = wa_parser.iter_status_events(p)
    assert ev == [("33612345678", "delivered", "wamid.abc", "")]
    assert wa_parser.is_j1_delivery_status("delivered")
    assert wa_parser.is_j1_delivery_status("read")
    assert not wa_parser.is_j1_delivery_status("sent")


def test_iter_status_events_failed_with_error():
    p = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "statuses": [
                                {
                                    "id": "wamid.fail",
                                    "status": "failed",
                                    "recipient_id": "33600000001",
                                    "errors": [
                                        {
                                            "code": 131047,
                                            "title": "Re-engagement message",
                                            "error_data": {
                                                "details": "Message failed to send because more than 24 hours have passed"
                                            },
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                ]
            }
        ],
    }
    ev = wa_parser.iter_status_events(p)
    assert len(ev) == 1
    assert ev[0][0] == "33600000001"
    assert ev[0][1] == "failed"
    assert "131047" in ev[0][3]


def test_to_e164_fr():
    assert wa_parser.to_e164_fr("33612345678") == "+33612345678"
    assert wa_parser.to_e164_fr("+33612345678") == "+33612345678"
    assert wa_parser.to_e164_fr("0612345678") == "+33612345678"
