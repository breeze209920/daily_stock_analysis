const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const { copy, configure, DEFAULTS, copyKeys } = require('../copy');

function withTempOverride(entries, run) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dsa-desktop-copy-'));
  const file = path.join(dir, 'desktop-copy.json');
  fs.writeFileSync(file, JSON.stringify(entries), 'utf8');
  configure({ overrideFile: file });
  try {
    return run(file);
  } finally {
    configure({ overrideFile: '' });
  }
}

test('默认文案可用，未配置时直接返回默认值', () => {
  configure({ overrideFile: '' });
  assert.equal(copy('desktop.update.upToDate'), '当前桌面端已是最新版本。');
  assert.equal(copyKeys.length, Object.keys(DEFAULTS).length);
});

test('未知键回退到键名，不渲染空白', () => {
  configure({ overrideFile: '' });
  assert.equal(copy('desktop.not.exist'), 'desktop.not.exist');
});

test('插值参数按 {name} 替换，缺失参数保留占位符', () => {
  configure({ overrideFile: '' });
  assert.equal(copy('desktop.update.downloaded', { version: '1.3.0' }), '新版本 1.3.0 已下载，可重启应用完成安装。');
  assert.equal(copy('desktop.update.downloaded'), '新版本 {version} 已下载，可重启应用完成安装。');
});

test('覆盖文件改写后无需重启即生效', () => {
  withTempOverride({ 'desktop.update.upToDate': '已经是最新版本了' }, (file) => {
    assert.equal(copy('desktop.update.upToDate'), '已经是最新版本了');
    fs.writeFileSync(file, JSON.stringify({ 'desktop.update.upToDate': '已是最新（二次改动）' }), 'utf8');
    const bumped = new Date(Date.now() + 5000);
    fs.utimesSync(file, bumped, bumped);
    assert.equal(copy('desktop.update.upToDate'), '已是最新（二次改动）');
  });
});

test('覆盖文件缺失或 JSON 非法时回退默认文案', () => {
  configure({ overrideFile: path.join(os.tmpdir(), 'dsa-desktop-copy-missing.json') });
  assert.equal(copy('desktop.update.upToDate'), '当前桌面端已是最新版本。');

  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dsa-desktop-copy-broken-'));
  const file = path.join(dir, 'desktop-copy.json');
  fs.writeFileSync(file, '{ not json', 'utf8');
  configure({ overrideFile: file });
  assert.equal(copy('desktop.update.upToDate'), '当前桌面端已是最新版本。');
  configure({ overrideFile: '' });
});
