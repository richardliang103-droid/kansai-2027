import pathlib
import subprocess
import unittest


class MealStatusTests(unittest.TestCase):
    def render(self, detail):
        source = (pathlib.Path(__file__).parents[1] / 'build_site.py').read_text()
        start = source.index('  const mealAcc = (m) => {')
        end = source.index('  const renderPlan = ', start)
        callback = source[start:end]
        import json
        program = 'const esc = x => String(x ?? ""); const safeUrl = x => x;\n' + callback
        program += '\nconsole.log(mealAcc(' + json.dumps({'slot': '晚餐', 'area': '梅田', 'items': [{'name': '萬野', 'detail': detail}, {'name': '備選', 'detail': '保留'}]}, ensure_ascii=False) + '));'
        return subprocess.run(['node', '-e', program], check=True, text=True, capture_output=True).stdout

    def test_pending_status_visible_when_collapsed(self):
        html = self.render('待訂位（預約成功後才轉正式行程），時段未定')
        self.assertIn('mealacc__pick">待訂位 萬野</span>', html)
        self.assertIn('<span class="pick">待訂位</span>', html)
        self.assertNotIn('首選 萬野', html)

    def test_regular_primary_is_unchanged(self):
        html = self.render('原本首選、現場排隊')
        self.assertIn('mealacc__pick">首選 萬野</span>', html)
        self.assertIn('<span class="pick">首選</span>', html)


if __name__ == '__main__':
    unittest.main()
