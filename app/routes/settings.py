"""Model connection settings; never render or return a saved API key."""
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from ..llm import client, registry, settings
from ..templating import templates

router = APIRouter()

@router.get('/settings')
async def settings_page(request: Request):
    config = settings.load()
    return templates.TemplateResponse(request, 'settings.html', {
        'active':'settings', 'base_url':config['base_url'], 'model':config['model'],
        'has_key':bool(config['api_key']), 'source':config['source'],
    }, headers={'Cache-Control':'no-store'})

@router.post('/settings/{action}')
async def update_settings(action: str, request: Request):
    if action not in ('save','test'):
        raise HTTPException(404)
    origin=request.headers.get('origin')
    if origin and (urlsplit(origin).scheme, urlsplit(origin).netloc)!=(request.url.scheme, request.url.netloc):
        raise HTTPException(403, '请从本应用的设置页面提交。')
    form=await request.form()
    try:
        config=settings.prepare(str(form.get('base_url') or ''),str(form.get('model') or ''),str(form.get('api_key') or ''))
    except ValueError as exc:
        return JSONResponse({'ok':False,'message':str(exc)},status_code=400,headers={'Cache-Control':'no-store'})
    if action=='save':
        try:
            settings.save(config)
        except OSError:
            return JSONResponse({'ok':False,'message':'保存失败，请检查本地数据目录是否可写。'},status_code=500)
        return JSONResponse({'ok':True,'message':'已保存，后续 AI 请求将使用这份配置。'},headers={'Cache-Control':'no-store'})
    provider=registry.Provider(id=0,label='连接测试',base_url=config['base_url'],api_key_ref=None,models=[config['model']],api_key=config['api_key'])
    try:
        await client.ping_provider(provider,config['model'])
    except Exception:
        # Upstream errors can echo request headers or tokens. Never forward them to the browser.
        return JSONResponse({'ok':False,'message':'连接测试失败，请检查服务地址、模型名称、Key 权限及网络。'},status_code=400,headers={'Cache-Control':'no-store'})
    return JSONResponse({'ok':True,'message':'连接成功。当前填写的配置可用；点击保存后生效。'},headers={'Cache-Control':'no-store'})
