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
    phase2, rest = rest.split('// v3:', 1)
    phase3, rest = rest.split('// v4:', 1)
    phase4, phase5 = rest.split('// v5:', 1)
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
    if version < 4:
        with connection:
            for sql in sql_values(phase4):
                connection.execute(sql)
    if version < 5:
        with connection:
            for sql in sql_values(phase5):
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
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 5)
                if version >= 0:
                    self.assertEqual(db.execute('SELECT content, image_base64 FROM messages').fetchall(), [('old question', '')])
                db.execute("INSERT INTO conversations(title,created_at,updated_at) VALUES('photo',1,1)")
                cid = db.execute('SELECT last_insert_rowid()').fetchone()[0]
                # Use the INSERT actually executed by AddMessage.
                method = SOURCE.split('procedure TSqliteChatRepository.AddMessage(', 1)[1]
                insert = re.search(r"'INSERT INTO messages.*?'", method).group(0)[1:-1]
                db.execute(insert, {'c': cid, 'r': 1, 't': 'describe', 'n': 1, 'i': image, 'dn': '', 'dt': '', 'fn': '', 'fb': '', 'fj': '', 'rb': ''})
                png = base64.b64encode((ROOT / 'tests/fixtures/generated-transparent.png').read_bytes()).decode('ascii')
                db.execute(insert, {'c': cid, 'r': 2, 't': 'generated JPEG', 'n': 2, 'i': image, 'dn': '', 'dt': '', 'fn': '', 'fb': '', 'fj': '', 'rb': ''})
                db.execute(insert, {'c': cid, 'r': 2, 't': 'generated PNG', 'n': 3, 'i': png, 'dn': '', 'dt': '', 'fn': '', 'fb': '', 'fj': '', 'rb': ''})
                db.execute(insert, {'c': cid, 'r': 1, 't': 'q', 'n': 4, 'i': '', 'dn': 'a.pdf', 'dt': 'текст', 'fn': '', 'fb': '', 'fj': '', 'rb': ''})
                db.execute(insert, {'c': cid, 'r': 2, 't': 'a', 'n': 5, 'i': '', 'dn': '', 'dt': '', 'fn': 'r.pdf', 'fb': 'JVBERg==', 'fj': '', 'rb': ''})
                db.commit()
                migrate(db)
                self.assertEqual(db.execute('SELECT image_base64 FROM messages WHERE conversation_id=?', (cid,)).fetchone()[0], image)
                self.assertEqual(db.execute('SELECT role, image_base64 FROM messages WHERE conversation_id=? AND role=2 AND file_name="" ORDER BY id', (cid,)).fetchall(), [(2, image), (2, png)])
                self.assertEqual(db.execute("SELECT doc_name, doc_text FROM messages WHERE conversation_id=? AND doc_name<>''", (cid,)).fetchall(), [('a.pdf', 'текст')])
                self.assertEqual(db.execute("SELECT file_name, file_base64 FROM messages WHERE conversation_id=? AND file_name<>''", (cid,)).fetchall(), [('r.pdf', 'JVBERg==')])
                db.execute('DELETE FROM conversations WHERE id=?', (cid,))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM messages WHERE conversation_id=?', (cid,)).fetchone()[0], 0)
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(insert, {'c': cid, 'r': 1, 't': 'orphan photo', 'n': 1, 'i': image, 'dn': '', 'dt': '', 'fn': '', 'fb': '', 'fj': '', 'rb': ''})


def method_body(name):
    return SOURCE.split(f'TSqliteChatRepository.{name}(', 1)[1].split('\nend;', 1)[0]


def literal_sql(text):
    """Склеивает строковые литералы Pascal в одно SQL-выражение."""
    return ''.join(m.group(1).replace("''", "'") for m in re.finditer(r"'((?:[^']|'')*)'", text))


class FilesTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.execute('PRAGMA foreign_keys = ON')
        migrate(self.db)
        self.db.execute("INSERT INTO conversations(title,created_at,updated_at) VALUES('t',1,1)")
        self.cid = self.db.execute('SELECT last_insert_rowid()').fetchone()[0]
        self.add_file_sql = literal_sql(method_body('AddFile').split('[', 1)[0])
        self.insert_message = re.search(r"'INSERT INTO messages.*?'", method_body('AddMessage')).group(0)[1:-1]
        body = method_body('LoadWorkspace')
        self.workspace_sql = literal_sql(body.split('LQuery.SQL.Text :=', 1)[1].split(';', 1)[0])

    def add_file(self, name, size=3):
        self.db.execute(self.add_file_sql, {'c': self.cid, 'n': name, 's': size, 'd': 'QUJD', 't': 1})
        return self.db.execute('SELECT last_insert_rowid()').fetchone()[0]

    def add_message(self, role, text, file_ids=()):
        self.db.execute(self.insert_message, {'c': self.cid, 'r': role, 't': text, 'n': 1, 'i': '', 'dn': '', 'dt': '',
                                              'fn': '', 'fb': '', 'fj': '', 'rb': ''})
        message_id = self.db.execute('SELECT last_insert_rowid()').fetchone()[0]
        for file_id in file_ids:
            self.db.execute('UPDATE files SET message_id = ? WHERE id = ? AND conversation_id = ?', (message_id, file_id, self.cid))
        return message_id

    def workspace(self):
        return [r[1] for r in self.db.execute(self.workspace_sql, {'c': self.cid}).fetchall()]

    def test_workspace_has_latest_version_of_linked_files_only(self):
        first = self.add_file('data.csv')
        self.add_message(1, 'q', [first])
        orphan = self.add_file('lost.txt')  # результат запроса, оборванного до сохранения ответа
        second = self.add_file('data.csv', 5)
        report = self.add_file('report.xlsx')
        self.add_message(2, 'a', [second, report])
        rows = self.db.execute(self.workspace_sql, {'c': self.cid}).fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows], [(report, 'report.xlsx'), (second, 'data.csv')])
        self.assertNotIn(orphan, [r[0] for r in rows])

    def test_deleting_messages_removes_their_files_and_restores_older_version(self):
        first = self.add_file('data.csv')
        self.add_message(1, 'q', [first])
        second = self.add_file('data.csv', 7)
        self.add_message(2, 'a', [second])
        delete = literal_sql(method_body('DeleteLastMessages').split('[', 1)[0].split('FConnection.ExecSQL(', 1)[1])
        self.db.execute(delete, {'c': self.cid, 'n': 1})
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM files WHERE id=?', (second,)).fetchone()[0], 0)
        rows = self.db.execute(self.workspace_sql, {'c': self.cid}).fetchall()
        self.assertEqual([(r[0], r[2]) for r in rows], [(first, 3)])

    def test_edit_updates_only_last_user_message(self):
        self.add_message(1, 'first')
        self.add_message(2, 'answer')
        self.add_message(1, 'second')
        self.add_message(2, 'answer 2')
        update = literal_sql(method_body('UpdateLastUserMessage').split('[', 1)[0].split('FConnection.ExecSQL(', 1)[1])
        self.db.execute(update, {'t': 'edited', 'c': self.cid, 'r': 1})
        self.assertEqual([r[0] for r in self.db.execute('SELECT content FROM messages ORDER BY id')],
                         ['first', 'answer', 'edited', 'answer 2'])

    def test_superseded_and_unlinked_files_are_removed(self):
        # две версии report.csv в одном ответе: первая вытесняется и удаляется, вторая остаётся и привязывается
        first = self.add_file('report.csv')
        second = self.add_file('report.csv', 9)
        delete_one = literal_sql(method_body('DeleteUnlinkedFile').split('[', 1)[0].split('FConnection.ExecSQL(', 1)[1])
        self.db.execute(delete_one, {'id': first})
        self.add_message(2, 'a', [second])
        # привязанный файл удалением «непривязанного» не затрагивается
        self.db.execute(delete_one, {'id': second})
        self.assertEqual([r[0] for r in self.db.execute('SELECT id FROM files')], [second])
        # остатки неудачных сохранений убираются целиком, привязанные остаются
        orphan = self.add_file('lost.txt')
        delete_all = literal_sql(method_body('DeleteUnlinkedFiles').split('[', 1)[0].split('FConnection.ExecSQL(', 1)[1])
        self.db.execute(delete_all, {'c': self.cid})
        self.assertEqual([r[0] for r in self.db.execute('SELECT id FROM files')], [second])
        self.assertNotIn(orphan, [r[0] for r in self.db.execute('SELECT id FROM files')])

    def test_reference_image_is_stored_with_the_message(self):
        self.db.execute(self.insert_message, {'c': self.cid, 'r': 1, 't': '/image blue', 'n': 1, 'i': 'JPEG', 'dn': '',
                                              'dt': '', 'fn': '', 'fb': '', 'fj': '', 'rb': 'PNGORIGINAL'})
        self.assertEqual(self.db.execute('SELECT image_base64, ref_base64 FROM messages').fetchall(), [('JPEG', 'PNGORIGINAL')])

    def test_conversation_delete_removes_files(self):
        file_id = self.add_file('a.txt')
        self.add_message(1, 'q', [file_id])
        self.db.execute('DELETE FROM messages WHERE conversation_id=?', (self.cid,))
        self.db.execute('DELETE FROM conversations WHERE id=?', (self.cid,))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM files').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
