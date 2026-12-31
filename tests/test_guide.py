"""Check the published guide without access to the author's Obsidian vault."""
import json
import re
import subprocess
import unittest
from unittest.mock import patch

import build_site as site


class GuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = (site.ROOT / "index.html").read_text(encoding="utf-8")
        payload = re.search(r"^const DATA = (\{.*\});$", cls.page, re.MULTILINE)
        cls.data = json.loads(payload[1])

    def test_template_reproduces_public_guide(self):
        # The private food note isn't in DATA. Keep its published cards verbatim.
        food = re.search(r'<section id="food">.*?</section>', self.page, re.DOTALL)[0]
        self.assertIn('class="food-card"', food)
        meta = json.loads(site.SITE_META.read_text(encoding="utf-8"))
        with patch.object(site, "render_food_section", return_value=food):
            output = site.render({**self.data, "meta": meta})
        self.assertTrue(output == self.page, "index.html is out of sync with the template or site_meta.json")

    def test_public_metadata(self):
        self.assertIn('name="robots" content="noindex, nofollow"', self.page)
        self.assertNotIn("privacy", self.data["meta"])
        self.assertNotIn("site_url", self.data["meta"])
        self.assertNotIn("food", self.data)
        for private_label in json.loads(site.SITE_META.read_text())["privacy"]["replacements"]:
            self.assertNotIn(private_label, self.page)

    def test_local_art_and_galleries_exist(self):
        paths = set(re.findall(r'assets/[\w./-]+\.(?:css|webp|svg|woff2|jpg)\b', self.page))
        for day in self.data["days"]:
            config = self.data["meta"]["days"][str(day["no"])]
            paths.update(f"assets/img/{slug}.jpg" for slug in config["gallery"])
        for path in paths:
            with self.subTest(asset=path):
                self.assertGreater((site.ROOT / path).stat().st_size, 0)

    def test_embedded_javascript_parses(self):
        scripts = re.findall(r"<script>(.*?)</script>", self.page, re.DOTALL)
        self.assertTrue(scripts)
        subprocess.run(["node", "--check", "-"], input="\n".join(scripts), text=True, check=True)

    def test_meal_shortcuts_only_link_to_available_results(self):
        start = site.HTML.index("const cuisines =")
        end = site.HTML.index("/* days */", start)
        program = """
        const assert = require('node:assert/strict');
        const esc = String;
        const foodCards = [
          {dataset: {cat: '壽喜燒', q: 'すき焼き'}},
          {dataset: {cat: '甜點', q: '手作布丁'}}
        ];
        """ + site.HTML[start:end] + """
        assert.match(mealTag('すき焼き老舗'), /data-goto="壽喜燒"/);
        assert.match(mealTag('布丁'), /data-goto="布丁"/);
        assert.match(mealTag('咖啡／甜點'), /data-goto="甜點"/);
        for (const label of ['自費', '同品牌二店／座位式', '未收錄餐點']) {
          assert.ok(mealTag(label).includes(label));
          assert.ok(!mealTag(label).includes('data-goto'));
        }
        """
        subprocess.run(["node"], input=program, text=True, check=True)

    def test_leaflet_loader_retries_after_failure(self):
        start = site.HTML.index("function loadLeaflet()")
        end = site.HTML.index("async function showMap", start)
        program = """
        const assert = require('node:assert/strict');
        let failScript = true;
        const headChildren = [];
        const window = {};
        const document = {
          createElement(tag) {
            const node = {
              tag, dataset: {}, removed: false,
              remove() {
                this.removed = true;
                const i = headChildren.indexOf(this);
                if (i >= 0) headChildren.splice(i, 1);
              }
            };
            return node;
          },
          head: {
            append(...nodes) {
              for (const node of nodes) {
                headChildren.push(node);
                queueMicrotask(() => {
                  if (node.tag === 'script' && failScript) {
                    node.onerror();
                  } else {
                    if (node.tag === 'script') window.L = {map() {}};
                    node.onload();
                  }
                });
              }
            }
          }
        };
        const $ = sel => sel === 'link[data-leaflet]' ? headChildren.find(n => n.tag === 'link' && 'leaflet' in n.dataset) || null : null;
        """ + site.HTML[start:end] + """
        (async () => {
          await assert.rejects(() => (leaflet ??= loadLeaflet()));
          assert.equal(leaflet, null);
          assert.equal(headChildren.filter(n => n.tag === 'link').length, 1);
          assert.equal(headChildren.filter(n => n.tag === 'script').length, 0);

          failScript = false;
          await (leaflet ??= loadLeaflet());
          assert.ok(window.L);
          assert.equal(headChildren.filter(n => n.tag === 'link').length, 1);
          assert.equal(headChildren.filter(n => n.tag === 'script').length, 1);
        })();
        """
        subprocess.run(["node"], input=program, text=True, check=True)


if __name__ == "__main__":
    unittest.main()
