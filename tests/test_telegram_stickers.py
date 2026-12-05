import io
import json
import tempfile
import threading
import unittest
from contextlib import ExitStack
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from qq_wx_bridge import external_source, telegram_stickers


TOKEN = '123456:TokenForLocalFixtureOnly'


class TelegramStickerTests(unittest.TestCase):
    def test_publish_readback_retry_and_import_over_http(self):
        published = {}
        uploads = []
        downloads = []

        class BotApi(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, data):
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                method = self.path.removeprefix(f'/bot{TOKEN}/')
                body = self.rfile.read(int(self.headers['Content-Length']))
                if method == 'createNewStickerSet':
                    header = self.headers['Content-Type'].encode('ascii')
                    form = BytesParser(policy=policy.default).parsebytes(
                        b'Content-Type: ' + header + b'\r\n\r\n' + body
                    )
                    parts = {
                        part.get_param('name', header='content-disposition'): part.get_payload(decode=True)
                        for part in form.iter_parts()
                    }
                    uploads.append(parts)
                    published.update(
                        name=parts['name'].decode(), title=parts['title'].decode(),
                        stickers=[{'file_id': 'sample'}],
                    )
                    result = True
                else:
                    params = json.loads(body)
                    if method == 'getMe':
                        result = {'username': 'Fixture_Bot'}
                    elif method == 'getStickerSet' and params['name'] == published.get('name'):
                        result = published
                    elif method == 'getStickerSet':
                        self.reply(400, b'{"ok":false,"error_code":400,"description":"Bad Request: STICKERSET_INVALID"}')
                        return
                    elif method == 'getFile' and params['file_id'] == 'sample':
                        result = {'file_path': 'stickers/file_1.webp'}
                    else:
                        self.reply(404, b'{"ok":false,"error_code":404}')
                        return
                self.reply(200, json.dumps({'ok': True, 'result': result}).encode())

            def do_GET(self):
                downloads.append(self.path)
                if self.path == f'/file/bot{TOKEN}/stickers/file_1.webp':
                    self.reply(200, uploads[0]['sticker_1.webp'])
                else:
                    self.reply(404, b'')

        with (ThreadingHTTPServer(('127.0.0.1', 0), BotApi) as server,
              tempfile.TemporaryDirectory() as tmp, ExitStack() as cleanup):
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            cleanup.callback(worker.join, 2)
            cleanup.callback(server.shutdown)
            with patch.object(telegram_stickers, '_API', f'http://127.0.0.1:{server.server_port}'):
                root = Path(tmp).resolve()
                still = root / 'still.png'
                animated = root / 'animated.gif'
                Image.new('RGBA', (32, 16), (255, 0, 0, 80)).save(still)
                Image.new('RGB', (2, 2), 'red').save(
                    animated, save_all=True, append_images=[Image.new('RGB', (2, 2), 'blue')],
                )
                controls = dict(should_stop=lambda: False, on_progress=lambda *args: None)
                paths = [still, still, animated]
                result = telegram_stickers.create_pack(paths, TOKEN, '123456', '试用', **controls)
                self.assertTrue(result['ok'])
                self.assertEqual(result['done'], 1)
                self.assertEqual(result['duplicates'], 1)
                self.assertEqual(result['failed'], [{'name': 'animated.gif', 'error': 'telegram_sticker_unsupported'}])
                self.assertEqual(telegram_stickers.create_pack(paths, TOKEN, '123456', '试用', **controls), result)
                self.assertEqual(len(uploads), 1)
                self.assertEqual(uploads[0]['user_id'], b'123456')
                self.assertEqual(json.loads(uploads[0]['stickers']), [
                    {'sticker': 'attach://sticker_1.webp', 'format': 'static', 'emoji_list': ['🙂']},
                ])
                encoded = uploads[0]['sticker_1.webp']
                with Image.open(io.BytesIO(encoded)) as image:
                    self.assertEqual((image.format, image.mode, image.size), ('WEBP', 'RGBA', (512, 256)))
                published['stickers'].append({'file_id': 'animated', 'is_animated': True})
                name = telegram_stickers.pack_name(result['url'])
                output = root / 'imported'
                imported = external_source.collect('telegram', output, token=TOKEN, pack=name, **controls)
                self.assertEqual(imported['added'], 1)
                self.assertEqual([item['error'] for item in imported['failed']], ['telegram_sticker_unsupported'])
                self.assertEqual(downloads, [f'/file/bot{TOKEN}/stickers/file_1.webp'])
                self.assertEqual(next(output.glob('*.webp')).read_bytes(), encoded)
