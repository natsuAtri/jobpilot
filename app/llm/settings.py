"""Single active model configuration, stored through the local secret store."""
import json
import os
from urllib.parse import urlsplit

from . import secrets

REF = 'workspace_llm'


def load() -> dict:
    raw = secrets.get_local_secret(REF)
    if raw:
        try:
            config = json.loads(raw)
            if isinstance(config, dict) and all(isinstance(config.get(k),str) and config[k] for k in ('base_url','model','api_key')):
                return {**config, 'source': '页面配置'}
        except (ValueError, TypeError):
            pass
    return {'base_url': os.environ.get('RA_LLM_BASE_URL','').strip(),
            'model': os.environ.get('RA_LLM_MODEL','').strip(),
            'api_key': os.environ.get('RA_LLM_API_KEY','').strip(), 'source': '环境配置'}


def prepare(base_url: str, model: str, api_key: str) -> dict:
    base_url, model, api_key = base_url.strip().rstrip('/'), model.strip(), api_key.strip()
    try:
        url = urlsplit(base_url)
        valid = url.scheme in ('http','https') and url.hostname and not url.username and not url.password and not url.query and not url.fragment
        url.port
    except ValueError:
        valid = False
    if not valid or any(c.isspace() for c in base_url):
        raise ValueError('请填写有效的 HTTP 或 HTTPS 服务地址，不要包含密钥、查询参数或片段。')
    if not model or len(model)>200 or any(ord(c)<32 for c in model):
        raise ValueError('请填写有效的模型名称。')
    current = load()
    if not api_key:
        if base_url != current['base_url'].rstrip('/'):
            raise ValueError('首次配置或更换服务地址时，请填写对应的 API Key。')
        api_key = current['api_key']
    if not api_key or len(api_key)>8192 or any(c.isspace() for c in api_key):
        raise ValueError('请填写有效的 API Key。')
    return {'base_url':base_url, 'model':model, 'api_key':api_key}


def save(config: dict) -> None:
    secrets.set_secret(REF, json.dumps(config, ensure_ascii=False))
