"""Adapter for the core system (SOAP). The rest of the code sees normal Python functions.

The core system is slow (2 to 6 seconds), drops sessions and is sometimes busy. This file handles all three:
a lost session means a new login, "busy" and network errors mean a new try after a short wait.
"""
import os
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date
from xml.sax.saxutils import escape

import requests

NAMESPACE = "http://starrhealth.example/core/v1"
WAITS = (0.5, 1, 2, 4, 8)  # seconds before each new try


class CoreError(Exception):
    """The core system did not give an answer, after all tries."""


class PolicyNotFound(CoreError):
    pass


class Refused(CoreError):
    """The core system understood the request and does not accept it. A new try cannot help."""


class CoreSystem:
    def __init__(self, url=None, user=None, password=None, post=requests.post, sleep=time.sleep, clock=time.monotonic):
        self.url = url or os.environ.get("STARR_CORE_URL", "")
        self.user, self.password = user or os.environ.get("STARR_CORE_USER", ""), password or os.environ.get("STARR_CORE_PASSWORD", "")
        self.post, self.sleep, self.clock = post, sleep, clock
        self.token, self.calls, self.started = None, 0, 0.0
        self.lock = threading.Lock()  # one call at a time, because the session is shared

    def send(self, operation: str, values: dict) -> dict:
        """One SOAP call. Returns {tag: text}. A fault gives {'ErrorCode': ...}."""
        body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in values.items())
        envelope = ('<?xml version="1.0" encoding="UTF-8"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
                    f'<soap:Body><{operation} xmlns="{NAMESPACE}">{body}</{operation}></soap:Body></soap:Envelope>')
        reply = self.post(self.url, data=envelope.encode("utf-8"), auth=(self.user, self.password), timeout=30,
                          headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f"{NAMESPACE}/{operation}"})
        tags = {e.tag.split("}")[-1]: (e.text or "").strip() for e in ET.fromstring(reply.content).iter()}
        if reply.status_code != 200 and "ErrorCode" not in tags:
            raise requests.HTTPError(f"HTTP {reply.status_code}")
        return tags

    def call(self, operation: str, **values) -> dict:
        with self.lock:
            problem = ""
            for wait in (*WAITS, None):
                try:
                    if self.token is None or self.calls >= 24 or self.clock() - self.started > 280:  # the limits are 25 calls and 300 seconds
                        self.token = None
                        self.token = self.send("Login", {"Username": self.user, "Password": self.password}).get("SessionToken")
                        self.calls, self.started = 0, self.clock()
                    if self.token:
                        self.calls += 1
                        tags = self.send(operation, {"SessionToken": self.token, **values})
                        problem = tags.get("ErrorCode", "")
                        if not problem:
                            return tags
                        if problem == "POLICY_NOT_FOUND":
                            raise PolicyNotFound(values.get("PolicyNumber"))
                        if problem == "INVALID_REQUEST":
                            raise Refused(f"{operation}: {tags.get('faultstring', problem)}")
                        if problem == "SESSION_EXPIRED":
                            self.token = None
                    else:
                        problem = "login failed"
                except (requests.RequestException, ET.ParseError) as error:
                    problem = f"{type(error).__name__}"
                if wait is not None:
                    self.sleep(wait)
            raise CoreError(f"{operation}: no answer from the core system ({problem})")

    def policy(self, number: str) -> dict:
        p = self.call("GetPolicy", PolicyNumber=number)
        return {"plan": p["Plan"], "name": p["MemberName"], "sex": p["Gender"], "date_of_birth": date.fromisoformat(p["DateOfBirth"]),
                "sum_insured": int(p["SumInsured"]), "policy_start": date.fromisoformat(p["FirstPolicyStartDate"])}

    def submit(self, claim_id: str, decision: str, payable: int, remarks: str, request_id: str) -> dict:
        """The same request_id always gives the first result, so a new try cannot create a second submission."""
        r = self.call("SubmitClaimDecision", ClaimId=claim_id, Decision=decision.upper(), PayableAmount=payable, Remarks=remarks, RequestId=request_id)
        return {"reference": r.get("ReferenceNumber", ""), "status": r.get("Status", "")}

    def status(self, claim_id: str) -> dict:
        r = self.call("GetClaimStatus", ClaimId=claim_id)
        return {"reference": r.get("ReferenceNumber", ""), "status": r.get("Status", ""), "payable": r.get("PayableAmount", "")}
