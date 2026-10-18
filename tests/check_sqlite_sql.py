"""Execute SQL extracted from the production Pascal repository in disposable SQLite.

This validates SQL/migration invariants only, not Delphi/FireDAC execution.
Run the native CameraVisionTests from the IDE for the complete repository path.
"""
import base64
from pathlib import Path
import re
import sqlite3
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'src/repository/uSqliteChatRepository.pas').read_text(encoding='utf-8-sig')
SCHEMA = SOURCE.split('procedure TSqliteChatRepository.EnsureSchema;', 1)[1].split('function TSqliteChatRepository.NowUnix', 1)[0]


def sql_values(section):
    expressions = re.findall(r'FConnection\.ExecSQL\((.*?)\);', section, re.S)
    result = []
    for expression in expressions:
        literals = re.finditer(r"QuotedStr\(''\)|'((?:[^']|'')*)'", expression)
        result.append(''.join("''" if value.group(0).startswith('QuotedStr') else value.group(1).replace("''", "'") for value in literals))
    return result


def migrate(connection):
    version = connection.execute('PRAGMA user_version').fetchone()[0]
    initial, rest = SCHEMA.split('if LVersion < 1 then', 1)
    phase1, rest = rest.split('// v2:', 1)
    phase2, phase3 = rest.split('// v3:', 1)
    for sql in sql_values(initial):
        connection.execute(sql)
    if version < 1:
        with connection:
            for sql in sql_values(phase1):
                connection.execute(sql)
    if version < 2:
        with connection:
            for sql in sql_values(phase2):
                connection.execute(sql)
    if version < 3:
        with connection:
            for sql in sql_values(phase3):
                connection.execute(sql)


class MigrationTests(unittest.TestCase):
    def test_new_and_both_legacy_versions(self):
        image = base64.b64encode((ROOT / 'tests/fixtures/vision-shapes.jpg').read_bytes()).decode('ascii')
        for version in (-1, 0, 1):
            with self.subTest(version=version), sqlite3.connect(':memory:') as db:
                db.execute('PRAGMA foreign_keys = ON')
                if version >= 0:
                    db.execute('CREATE TABLE conversations (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)')
                    reference = ' REFERENCES conversations(id) ON DELETE CASCADE' if version == 1 else ''
                    db.execute(f'CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER NOT NULL{reference}, role INTEGER NOT NULL, content TEXT NOT NULL, created_at INTEGER NOT NULL)')
                    db.execute("INSERT INTO conversations VALUES(1, 'old', 1, 1)")
                    db.execute("INSERT INTO messages VALUES(1, 1, 1, 'old question', 1)")
                    if version == 0:
                        db.execute("INSERT INTO messages VALUES(2, 999, 1, 'orphan', 1)")
                    db.execute(f'PRAGMA user_version = {version}')
                    db.commit()
                migrate(db)
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 3)
                if version >= 0:
                    self.assertEqual(db.execute('SELECT content, image_base64 FROM messages').fetchall(), [('old question', '')])
                db.execute("INSERT INTO conversations(title,created_at,updated_at) VALUES('photo',1,1)")
                cid = db.execute('SELECT last_insert_rowid()').fetchone()[0]
                # Use the INSERT actually executed by AddMessage.
                method = SOURCE.split('procedure TSqliteChatRepository.AddMessage(', 1)[1]
                insert = re.search(r"'INSERT INTO messages.*?'", method).group(0)[1:-1]
                db.execute(insert, {'c': cid, 'r': 1, 't': 'describe', 'n': 1, 'i': image, 'dn': '', 'dt': '', 'fn': '', 'fb': ''})
                png = base64.b64encode((ROOT / 'tests/fixtures/generated-transparent.png').read_bytes()).decode('ascii')
                db.execute(insert, {'c': cid, 'r': 2, 't': 'generated JPEG', 'n': 2, 'i': image, 'dn': '', 'dt': '', 'fn': '', 'fb': ''})
                db.execute(insert, {'c': cid, 'r': 2, 't': 'generated PNG', 'n': 3, 'i': png, 'dn': '', 'dt': '', 'fn': '', 'fb': ''})
                db.execute(insert, {'c': cid, 'r': 1, 't': 'q', 'n': 4, 'i': '', 'dn': 'a.pdf', 'dt': 'текст', 'fn': '', 'fb': ''})
                db.execute(insert, {'c': cid, 'r': 2, 't': 'a', 'n': 5, 'i': '', 'dn': '', 'dt': '', 'fn': 'r.pdf', 'fb': 'JVBERg=='})
                db.commit()
                migrate(db)
                self.assertEqual(db.execute('SELECT image_base64 FROM messages WHERE conversation_id=?', (cid,)).fetchone()[0], image)
                self.assertEqual(db.execute('SELECT role, image_base64 FROM messages WHERE conversation_id=? AND role=2 AND file_name="" ORDER BY id', (cid,)).fetchall(), [(2, image), (2, png)])
                self.assertEqual(db.execute("SELECT doc_name, doc_text FROM messages WHERE conversation_id=? AND doc_name<>''", (cid,)).fetchall(), [('a.pdf', 'текст')])
                self.assertEqual(db.execute("SELECT file_name, file_base64 FROM messages WHERE conversation_id=? AND file_name<>''", (cid,)).fetchall(), [('r.pdf', 'JVBERg==')])
                db.execute('DELETE FROM conversations WHERE id=?', (cid,))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM messages WHERE conversation_id=?', (cid,)).fetchone()[0], 0)
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(insert, {'c': cid, 'r': 1, 't': 'orphan photo', 'n': 1, 'i': image, 'dn': '', 'dt': '', 'fn': '', 'fb': ''})


if __name__ == '__main__':
    unittest.main(verbosity=2)
