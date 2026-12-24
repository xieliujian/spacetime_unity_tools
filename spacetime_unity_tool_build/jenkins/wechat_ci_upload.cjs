#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');

function requireEnvironment(name) {
  const value = (process.env[name] || '').trim();
  if (!value) {
    throw new Error('缺少环境变量 ' + name);
  }
  return value;
}

function loadMiniprogramCi() {
  const configuredModule = (process.env.MINIPROGRAM_CI_MODULE || '').trim();
  const modulePath = configuredModule
    ? path.resolve(configuredModule)
    : path.join(__dirname, 'wechat-ci', 'node_modules', 'miniprogram-ci');
  try {
    return require(modulePath);
  } catch (error) {
    throw new Error('无法加载 miniprogram-ci：' + modulePath + '，' + error.message);
  }
}

function parseRobot() {
  const rawValue = (process.env.WECHAT_UPLOAD_ROBOT || '1').trim();
  const robot = Number(rawValue);
  const isValid = Number.isInteger(robot) && robot >= 1 && robot <= 30;
  if (!isValid) {
    throw new Error('WECHAT_UPLOAD_ROBOT 必须是 1 到 30 的整数');
  }
  return robot;
}

async function main() {
  const appid = requireEnvironment('WECHAT_APPID');
  const projectPath = path.resolve(requireEnvironment('WECHAT_PROJECT_PATH'));
  const privateKeyPath = path.resolve(requireEnvironment('WECHAT_UPLOAD_PRIVATE_KEY_PATH'));
  const version = requireEnvironment('WECHAT_CODE_VERSION');
  const desc = requireEnvironment('WECHAT_CODE_DESC');
  const robot = parseRobot();

  if (!fs.existsSync(path.join(projectPath, 'project.config.json'))) {
    throw new Error('小游戏目录缺少 project.config.json：' + projectPath);
  }
  if (!fs.existsSync(privateKeyPath)) {
    throw new Error('代码上传密钥文件不存在：' + privateKeyPath);
  }

  const ci = loadMiniprogramCi();
  const project = new ci.Project({
    appid,
    type: 'miniGame',
    projectPath,
    privateKeyPath,
    ignores: [],
  });

  console.log('[wechat-ci] 开始上传小游戏开发版：AppID=' + appid + '，版本=' + version +
    '，Robot=' + robot);
  const result = await ci.upload({
    project,
    version,
    desc,
    setting: {
      useProjectConfig: true,
    },
    robot,
    threads: 2,
    onProgressUpdate: (progress) => {
      if (!progress) {
        return;
      }
      const message = progress._msg || progress.message || progress.status;
      if (message) {
        console.log('[wechat-ci] ' + message);
      }
    },
  });
  const summary = result || {};
  console.log('[wechat-ci] upload_result=' + JSON.stringify(summary));
  console.log('[wechat-ci] 上传成功：开发版已进入微信公众平台版本管理，尚未提审。');
}

main().catch((error) => {
  const message = error && error.message ? error.message : String(error);
  console.error('[wechat-ci] 上传失败：' + message);
  process.exitCode = 1;
});
