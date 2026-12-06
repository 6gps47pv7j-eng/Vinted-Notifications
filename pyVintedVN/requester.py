import json
import proxies
import sys
import os
import db
import random
import requests
from requests.exceptions import HTTPError

# curl_cffi imite l'empreinte réseau (TLS) d'un vrai Chrome : Vinted/Cloudflare
# refusent souvent les requêtes de la librairie "requests" classique.
try:
    from curl_cffi import requests as cffi_requests
except Exception:  # librairie absente -> on retombe sur requests
    cffi_requests = None


def new_session():
    if cffi_requests is not None:
        return cffi_requests.Session(impersonate="chrome")
    return requests.Session()


def cookie_names(session):
    try:
        return sorted(dict(session.cookies).keys())
    except Exception:
        return []

# Add the parent directory to sys.path to import logger
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from logger import get_logger

# Get logger for this module
logger = get_logger(__name__)


MODERN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
)


class Requester:
    """
    A class for handling HTTP requests to Vinted.

    This class manages session headers, cookies, and provides methods for making
    HTTP requests with retry logic for handling authentication issues.
    """

    def __init__(self, debug=False):
        """
        Initialize the Requester with default headers and session.

        Sets up the request headers with a randomly selected User-Agent,
        initializes the session, and configures default settings.

        Args:
            debug (bool, optional): Whether to print debug messages. Defaults to False.
        """

        # Add the parent directory to sys.path to import db
        sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import db

        # Get user agents and default headers from the database
        user_agents_json = db.get_parameter("user_agents")
        default_headers_json = db.get_parameter("default_headers")

        # Parse JSON strings
        user_agents = json.loads(user_agents_json) if user_agents_json else []
        default_headers = (
            json.loads(default_headers_json) if default_headers_json else {}
        )

        self.HEADER = {
            # Grabs a user agent from the database
            **(default_headers or {}),
            "User-Agent": MODERN_UA,
        }
        self.VINTED_AUTH_URL = "https://www.vinted.fr/"
        self.locale = "www.vinted.fr"
        self.MAX_RETRIES = 3
        self.TIMEOUT = 20  # secondes : évite que le bot reste bloqué si Vinted ne répond pas
        self.session = new_session()
        if cffi_requests is None:
            self.session.headers.update(self.HEADER)
        logger.info(f"Client HTTP Vinted : {'curl_cffi (Chrome)' if cffi_requests else 'requests'}")
        self.debug = debug

        if self.debug:
            logger.debug(f"Using User-Agent: {self.HEADER['User-Agent']}")

    def set_locale(self, locale):
        """
        Change de domaine Vinted (www.vinted.fr, www.vinted.be...).
        Les cookies sont réinitialisés seulement si le domaine change.
        """
        new_url = f"https://{locale}/"
        if new_url != self.VINTED_AUTH_URL:
            self.session.cookies.clear()
        self.locale = locale
        self.VINTED_AUTH_URL = new_url
        self.HEADER.pop("Host", None)  # le Host dépend de l'URL (www. ou api.)
        self.HEADER["User-Agent"] = MODERN_UA
        if cffi_requests is None:
            self.session.headers.update(self.HEADER)
            self.session.headers.pop("Host", None)

    def get_api_host(self):
        """'www.vinted.fr' -> 'api.vinted.fr'"""
        locale = getattr(self, "locale", "www.vinted.fr")
        if locale.startswith("www."):
            locale = locale[4:]
        return f"api.{locale}"

    def _cookie(self, name):
        try:
            return dict(self.session.cookies).get(name)
        except Exception:
            return None

    def _api_headers(self):
        """En-têtes exigés par api.vinted.<tld>/svc-catalogue : jeton Bearer + anon_id."""
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            "Referer": self.VINTED_AUTH_URL,
            "Origin": self.VINTED_AUTH_URL.rstrip("/"),
        }
        token = self._cookie("access_token_web")
        anon_id = self._cookie("anon_id")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if anon_id:
            headers["x-anon-id"] = anon_id
        return headers

    def get(self, url, params=None):
        """
        Make a GET request with retry logic.

        If a 401 status code is received, it will attempt to refresh cookies
        and retry the request up to MAX_RETRIES times.

        Args:
            url (str): The URL to request
            params (dict, optional): Query parameters for the request

        Returns:
            requests.Response: The response object if successful

        Raises:
            HTTPError: If the request fails after all retries
        """

        # Set a random proxy for this request
        proxy_configured = proxies.configure_proxy(self.session)
        if self.debug and proxy_configured:
            logger.debug(f"Using proxy: {self.session.proxies}")

        tried = 0
        new_session = False
        while tried < self.MAX_RETRIES:
            tried += 1
            is_api = "/svc-catalogue/" in url or "//api." in url
            if is_api and not self._cookie("access_token_web"):
                self.set_cookies()
            req_headers = self._api_headers() if is_api else None
            response = self.session.get(url, params=params, headers=req_headers, timeout=self.TIMEOUT)
            if True:
                if response.status_code != 200:
                    logger.warning(
                        f"Vinted a répondu HTTP {response.status_code} (essai {tried}/{self.MAX_RETRIES}) "
                        f"pour {url.split('?')[0]} — cookies: {cookie_names(self.session)} — "
                        f"réponse: {response.text[:200]!r}"
                    )
                if response.status_code in (401, 403) and tried < self.MAX_RETRIES:
                    print(f"Cookies invalid, retrying {tried}/{self.MAX_RETRIES}")
                    if self.debug:
                        logger.debug(
                            f"Cookies invalid retrying {tried}/{self.MAX_RETRIES}"
                        )
                    self.set_cookies()
                elif response.status_code == 200:
                    return response
                elif tried == self.MAX_RETRIES:
                    # If we've reached max retries, return the last response
                    # even if it's not a 200 status code

                    # New try : if we still get a 401 or 403, we reset the session
                    if response.status_code in (401, 403) and not new_session:
                        # Log the error details for 401 and 403 errors, including headers and body snippet
                        logger.error(
                            f"Received {response.status_code} error for URL: {url}\n"
                            f"Response headers: {dict(response.headers)}\n"
                            f"Response body (first 500 chars): {response.text[:500]}"
                        )

                        new_session = True
                        self.session = new_session()
                        if cffi_requests is None:
                            self.session.headers.update(self.HEADER)
                        # proxy
                        proxy_configured = proxies.configure_proxy(self.session)
                        if self.debug:
                            logger.debug(
                                f"Session reset due to {response.status_code} error"
                            )
                        tried = 0
                        continue
                    return response

        # This should only happen if the loop exits without returning
        raise HTTPError(
            f"Failed to get a valid response after {self.MAX_RETRIES} attempts"
        )

    def post(self, url, params=None):
        """
        Make a POST request.

        Args:
            url (str): The URL to request
            params (dict, optional): Parameters for the request

        Returns:
            requests.Response: The response object if successful

        Raises:
            HTTPError: If the request fails
        """
        # Set a random proxy for this request
        proxy_configured = proxies.configure_proxy(self.session)
        if self.debug and proxy_configured:
            logger.debug(f"Using proxy: {self.session.proxies}")

        response = self.session.post(url, params)
        response.raise_for_status()
        return response

    def set_cookies(self):
        """
        Récupère un cookie d'accès anonyme (access_token_web) en ouvrant une vraie
        page Vinted, comme le ferait un navigateur. Sans ce cookie, l'API renvoie 401.
        """
        self.session.cookies.clear()
        html_headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            "Upgrade-Insecure-Requests": "1",
        }
        for path in ("", "catalog"):
            try:
                r = self.session.get(
                    self.VINTED_AUTH_URL + path,
                    headers=html_headers,
                    timeout=self.TIMEOUT,
                )
                has_token = "access_token_web" in cookie_names(self.session)
                logger.info(
                    f"Cookies Vinted: GET {self.VINTED_AUTH_URL + path} -> HTTP {r.status_code}, "
                    f"access_token_web={'OK' if has_token else 'ABSENT'}"
                )
                if has_token:
                    return True
            except Exception as e:
                logger.error(f"Cookies Vinted: erreur sur {self.VINTED_AUTH_URL + path}: {e}")
        return False

    def update_cookies(self, cookies: dict):
        """
        Update the session cookies with the provided dictionary.

        Args:
            cookies (dict): Dictionary of cookies to update
        """
        self.session.cookies.update(cookies)
        if self.debug:
            logger.debug(f"Cookies manually updated ({len(cookies)} cookies received)")

    # Alias for backward compatibility
    setLocale = set_locale
    setCookies = set_cookies


# Singleton instance of the Requester class
requester = Requester()
