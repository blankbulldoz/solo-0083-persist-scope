import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import api
from .catalog import Catalog
from .errors import InputError
from .sessions import SessionStore

MAX_BODY = 256 * 1024
WEB = api.ROOT / 'web'


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, body, content_type):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, value):
        self.respond(status, json.dumps(value, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8')

    def handle_request(self, method):
        path = urlsplit(self.path).path
        try:
            if path.startswith(api.PREFIX + '/'):
                route = path.removeprefix(api.PREFIX)
                value = api.get(self.server.catalog, self.server.sessions, route) if method == 'GET' else api.post(
                    self.server.catalog, self.server.sessions, route, self.read_json())
                self.json(200, value)
            elif method == 'GET':
                self.static(path)
            else:
                raise InputError('missing_route', '没有此接口。', 404)
        except InputError as error:
            self.json(error.status, {'error': error.code, 'message': str(error)})
        except RuntimeError as error:
            self.json(400, {'error': 'session_state', 'message': str(error)})

    def read_json(self):
        length = self.headers.get('Content-Length', '')
        if not length.isascii() or not length.isdecimal() or len(length) > 8 or int(length) > MAX_BODY:
            raise InputError('bad_length', '请求体为空或超出 256 KiB 限制。', 413)
        if self.headers.get_content_type() != 'application/json':
            raise InputError('bad_content_type', '请求须为 JSON。', 415)
        try:
            return json.loads(self.rfile.read(int(length)).decode('utf-8'))
        except (ValueError, RecursionError) as error:
            raise InputError('bad_json', '无法读取 UTF-8 JSON。') from error

    def static(self, path):
        target = (WEB / ('index.html' if path == '/' else path.lstrip('/'))).resolve()
        if not target.is_relative_to(WEB) or not target.is_file():
            raise InputError('missing_page', '找不到此页面。', 404)
        kind = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        self.respond(200, target.read_bytes(), kind + '; charset=utf-8')

    def do_GET(self):
        self.handle_request('GET')

    def do_POST(self):
        self.handle_request('POST')


def open_server(port, path):
    catalog = Catalog(path)
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.catalog = catalog
    server.sessions = SessionStore()
    return server
