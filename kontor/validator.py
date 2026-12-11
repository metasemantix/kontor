"""Independent XRechnung/EN 16931 validation through the pinned KoSIT CLI."""
from dataclasses import dataclass, field
import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
import zipfile

from .xmlsafe import parse

VERSION = "KoSIT 1.6.3 / XRechnung 3.0.2 (2026-08-31; CEN 1.3.16)"
JAR = "validator-1.6.3-standalone.jar"
JAR_HASH = "799e64befca97d4080e03608c80b85dd5a5ecc5f4ae4f35d1116ec2855b9a7c9"
CONFIG = "xrechnung-3.0.2-validator-configuration-2026-08-31.zip"
CONFIG_HASH = "2530cd107c414511c5d0462ec10f886910395abfca820db82e83d70bf01221a8"
VARL = "{http://www.xoev.de/de/validator/varl/1}"
SCENARIO = "{http://www.xoev.de/de/validator/framework/1/scenarios}"


@dataclass
class Finding:
    code: str
    level: str
    message: str


@dataclass
class Result:
    status: str
    digest: str
    version: str = VERSION
    schema: bool = False
    business: bool = False
    findings: list[Finding] = field(default_factory=list)

    @property
    def accepted(self):
        return self.status == "accepted" and self.schema and self.business


def describe(result):
    states = {"accepted": "Offizielle Prüfung bestanden", "invalid": "Offizielle Prüfung fehlgeschlagen",
              "unavailable": "Offizielle Prüfung nicht verfügbar", "unsupported": "Profil nicht unterstützt"}
    title = states[result.status]
    if result.schema:
        title += " · XML-Schema geprüft"
    if result.business:
        title += " · Geschäftsregeln geprüft"
    levels = {"warning": "Warnung", "information": "Hinweis", "error": "Fehler", "fatal": "Fehler"}
    return "\n".join([title, result.version,
                      *(f"{levels.get(f.level, f.level)} [{f.code}] {f.message}" for f in result.findings)])


def verified_configuration(assets: Path, destination: Path):
    archive = assets / CONFIG
    if hashlib.sha256(archive.read_bytes()).hexdigest() != CONFIG_HASH:
        raise ValueError
    with zipfile.ZipFile(archive) as package:
        # The complete archive is matched against the official published digest.
        package.extractall(destination)


def validate(data: bytes, profile: str, assets: Path | None) -> Result:
    digest = hashlib.sha256(data).hexdigest()
    if profile not in ("XRechnung", "XRechnung Extension", "EN 16931"):
        return Result("unsupported", digest)
    try:
        parse(data)
    except ValueError as exc:
        return Result("invalid", digest, findings=[Finding("XML", "error", str(exc))])
    java = shutil.which("java")
    if assets is None or java is None:
        return Result("unavailable", digest)
    try:
        with TemporaryDirectory(prefix="kontor-validation-") as temp:
            work = Path(temp).resolve()
            source, config, jar = work / "invoice.xml", work / "config", work / JAR
            jar.write_bytes((assets / JAR).read_bytes())
            if hashlib.sha256(jar.read_bytes()).hexdigest() != JAR_HASH:
                raise ValueError
            verified_configuration(assets, config)
            source.write_bytes(data)
            # Java 21 policy deliberately grants no SocketPermission.
            policy = work / "local.policy"
            policy.write_text("""grant {
                permission java.util.PropertyPermission "*", "read,write";
                permission java.lang.RuntimePermission "*";
                permission java.lang.reflect.ReflectPermission "suppressAccessChecks";
                permission java.security.SecurityPermission "*";
                permission java.util.logging.LoggingPermission "control";
                permission java.io.FilePermission "${java.io.tmpdir}", "read,write,delete";
                permission java.io.FilePermission "${java.io.tmpdir}${/}-", "read,write,delete";
                permission java.io.FilePermission "${java.home}${/}-", "read";
            };""", encoding="utf-8")
            env = {key: value for key, value in os.environ.items()
                   if key not in {"JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH"}}
            # KoSIT probes stdin with available(), which fails on the Windows NUL device.
            empty_input = work / "stdin"
            empty_input.touch()
            with empty_input.open("rb") as stdin:
                subprocess.run(
                    [java, "-Xmx384m", "-Djava.security.manager=default",
                     f"-Djava.security.policy=={policy.as_uri()}",
                     f"-Djava.io.tmpdir={work}",
                     "-Djavax.xml.accessExternalDTD=", "-Djavax.xml.accessExternalSchema=file",
                     "-Djavax.xml.accessExternalStylesheet=file",
                     "-jar", str(jar), "-r", str(config), "-s", str(config / "scenarios.xml"),
                     "-o", str(work), str(source)],
                    cwd=work, env=env, stdin=stdin, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=30, check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            report_file = work / "invoice-report.xml"
            if report_file.stat().st_size > 32 * 1024 * 1024:
                raise ValueError
            return read_report(report_file, digest, profile)
    except (OSError, ValueError, ET.ParseError, zipfile.BadZipFile, subprocess.TimeoutExpired):
        return Result("unavailable", digest)


def read_report(path, digest, profile):
    def name(tag):
        return VARL + tag

    report = ET.parse(path).getroot()
    hash_value = report.findtext(f".//{name('hashValue')}")
    if base64.b64encode(bytes.fromhex(digest)).decode() != hash_value:
        raise ValueError("Prüfbericht gehört zu anderen Daten.")
    matched = report.find(name("scenarioMatched"))
    if matched is None:
        return Result("unsupported", digest)
    title = matched.findtext(f"{SCENARIO}scenario/{SCENARIO}name", "")
    scenario = title.split(" (", 1)[0]
    expected_scenario = "EN16931" if profile == "EN 16931" else "EN16931 " + profile
    if scenario != expected_scenario:
        return Result("unsupported", digest)
    # The pinned configuration uses two Schematron steps for XRechnung,
    # and one for the underlying EN scenario used by eligible CII attachments.
    steps = {step.get("id"): step.get("valid") == "true"
             for step in matched.findall(name("validationStepResult"))}
    findings = [Finding(node.get("code", "KoSIT"), node.get("level", "error"),
                        " ".join((node.text or "").split()))
                for node in matched.iter(name("message"))]
    schema = steps.get("val-xsd", False)
    expected = ("val-sch.1", "val-sch.2") if profile.startswith("XRechnung") else ("val-sch.1",)
    accepted = report.find(f"{name('assessment')}/{name('accept')}") is not None
    # KoSIT can downgrade a raw Schematron failure for a particular scenario.
    # Require each step to have run and use the assessment and effective severity.
    business = (accepted and steps.get("val-xml", False) and
                all(key in steps for key in expected) and
                not any(f.level in {"error", "fatal"} for f in findings))
    status = "accepted" if accepted and schema and business else "invalid"
    return Result(status, digest, schema=schema, business=business, findings=findings)
