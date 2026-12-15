from typing import Optional, Type
from urllib.parse import unquote

from bubot.core.Obj import Obj
from bubot_helpers.Action import Action
from bubot_helpers.ActionDecorator import async_action
from bubot_helpers.ExtException import KeyNotFound, AccessDenied
import os


class DeviceApi:
    def __init__(self, response, *, db=None, **kwargs):
        self.response = response
        self.db = db
        self.filter_fields = {}
        self.list_limit = 1000

    @staticmethod
    def get_device(view):
        return view.app['device']


class ObjApi(DeviceApi):
    handler: Optional[Type[Obj]] = None
    extension = False
    mandatory_field_in_list_filter = []
    app_access = []

    async def check_right(self, view, handler, level=3):
        if not view.app.get('need_auth'):
            return
        if self.handler:
            if self.handler.is_subtype and self.handler.is_subtype != handler.__class__.__name__:
                obj_name = f'{self.handler.is_subtype}/{handler.__class__.__name__}'
            else:
                obj_name = handler.__class__.__name__
        else:
            obj_name = handler.__class__.__name__
        await view.check_right(account=handler.db, object=obj_name, level=level)

    @async_action
    async def api_read(self, view, *, _action=None, **kwargs):
        handler, data = await self.prepare_json_request(view)
        await self.check_right(view, handler, 1)
        _id = data.get('id')
        handler = _action.add_stat(await handler.find_by_id(_id))
        return self.response.json_response(handler.data)

    @async_action
    async def api_read_by_key(self, view, *, _action=None, **kwargs):
        handler, data = await self.prepare_json_request(view)
        await self.check_right(view, handler, 1)
        try:
            key = data['Key']
        except KeyError as err:
            raise KeyNotFound(message='Не заполен обязательный параметр', detail=err)
        extra_fields = data.get('ExtraFields')
        result = _action.add_stat(await handler.read_by_key(key, extra_fields=extra_fields))
        return self.response.json_response(result)

    # @async_action
    # async def prepare_create_data(self, handler, data, **kwargs):
    #     return data

    @async_action
    async def api_delete(self, view, **kwargs):
        handler, data = await self.prepare_json_request(view)
        await self.check_right(view, handler, 3)
        await handler.delete_one(data['_id'])
        # await handler.update()
        return self.response.json_response(handler.data)

    @async_action
    async def api_delete_bulk(self, view, *, _action=None, **kwargs):
        handler, data = await self.prepare_json_request(view)
        await self.check_right(view, handler, 3)
        filter = data.get('Filter')
        # if filter:
        #     _items = filter.pop('Marked', [])
        #     ids = []
        #     for item in _items:
        #         if isinstance(item, str):
        #             ids.append(item)
        #         else:
        #             ids.append(item['_id'])
        #     if ids:
        #         filter = {'_id': {'$in': ids}}
        _action.add_stat(await self._before_delete_bulk(view, handler, filter))
        result = _action.add_stat(await handler.delete_bulk(filter))
        return self.response.json_response(result)

    @async_action
    async def _before_delete_bulk(self, view, handler, filter, *, _action=None, **kwargs):
        pass

    @async_action
    async def api_create(self, view, *, _action: Action = None, **kwargs):
        handler, data = await self.prepare_json_request(view)
        handler = handler.init_by_data(data)
        await self.check_right(view, handler, 3)
        # data = _action.add_stat(await self.prepare_create_data(handler, data))
        # handler.init_by_data(data)
        await handler.create()
        return self.response.json_response(handler.data)

    @async_action
    async def api_write(self, view, **kwargs):
        handler, data = await self.prepare_json_request(view)
        await self.check_right(view, handler, 3)
        handler = handler.init_by_data(data)
        await handler.update()
        return self.response.json_response(handler.data)

    @async_action
    async def api_write_by_key(self, view, **kwargs):
        handler, data = await self.prepare_json_request(view)
        await self.check_right(view, handler, 3)
        await handler.update_by_key(data)
        return self.response.json_response(handler.data)

    @async_action
    async def api_update(self, view, **kwargs):
        return await self.api_write(view, **kwargs)

    @async_action
    async def api_list(self, view, *, _action: Action = None, **kwargs):
        handler, data = await self.prepare_json_request(view, **kwargs)
        await self.check_right(view, handler, 3)
        _data = self.prepare_list_filter(view, handler, data)
        data = _action.add_stat(await handler.list(**_data))
        data = _action.add_stat(await self.list_convert_result(data))
        return self.response.json_response(data)

    def prepare_list_filter(self, view, handler, data):
        filter = {}
        _extra_fields = data.get('ExtraFields', [])
        _filter = data.get('Filter', {})
        nav = data.get('Pagination', {})
        limit = int(nav.get('PageSize', 25))
        page = int(nav.get('Page', 1))

        for elem in self.mandatory_field_in_list_filter:
            try:
                _filter[elem]
            except KeyError as err:
                raise KeyNotFound(message='Отсутствует обязательный параметр', detail=str(err))

        if limit == -1:
            limit = None
        for key in _filter:
            if key in self.filter_fields:
                self.filter_fields[key](filter, key, _filter[key])
            else:
                filter[key] = _filter[key]
        result = {
            'extra_fields': _extra_fields,
            'filter': filter
        }

        if limit:
            result['limit'] = limit
            if page:
                result['skip'] = (int(page) - 1) * limit
        return result

    @async_action
    async def list_convert_result(self, data, *, _action: Action = None):
        return data

    def _init_handler(self, view, data=None):
        handler: Optional[Obj, None] = None
        app_name = view.request.match_info['device']
        if self.app_access and app_name not in self.app_access:
            raise AccessDenied(detail='app')
        if self.handler:
            handler = self.handler(view.storage, session=view.session, app_name=app_name)
            request_subtype = view.request.match_info.get('subtype')
            subtype = data.get('subtype', request_subtype) if data else request_subtype
            if subtype:
                handler = handler.init_subtype(subtype)
            handler.init()
        return handler

    async def _handle_multipart_upload_files(self, view, loader):
        results = []
        reader = await view.request.multipart()

        params = {}
        files = []  # Список кортежей (filename, relative_path, content_bytes)

        while True:
            part = await reader.next()
            if part is None:
                break

            if part.filename is None:
                # Это параметр
                param_name = part.name
                param_value = await part.text()
                params[param_name] = param_value

            else:
                # Это файл - читаем напрямую в память
                filename = part.filename  # Полный путь с директориями
                content_bytes = bytearray()

                while True:
                    chunk = await part.read_chunk()  # Читаем порциями
                    if not chunk:
                        break
                    content_bytes.extend(chunk)

                files.append((
                    os.path.basename(filename),  # Имя файла
                    os.path.dirname(filename) or '',  # Относительный путь
                    bytes(content_bytes)  # Содержимое как bytes
                ))

        if not files:
            return self.response.json_response({'error': 'No files uploaded'}, status=400)

        # Получаем обработчик
        handler = self._init_handler(view)

        # Обрабатываем файлы
        for filename, relative_path, content_bytes in files:
            await loader(handler, params, filename, relative_path, content_bytes, results)

        # Формируем ответ
        successful = sum(1 for r in results if r['success'])

        return self.response.json_response({
            'status': 'complete',
            'total_files': len(files),
            'successful': successful,
            'failed': len(files) - successful,
            'results': results
        })

    async def prepare_json_request(self, view, **kwargs):
        data = await view.loads_json_request_data(view)
        handler = self._init_handler(view, data)
        return handler, data

    @staticmethod
    def unquote_request_query(query):
        _query = dict(query)
        for elem in _query:
            _query[elem] = unquote(_query[elem])
        return _query

    @staticmethod
    def _init_subtype(handler, data):
        try:
            subtype = data.pop('subtype')
        except (KeyError, TypeError):
            subtype = None
        return handler.init_subtype(subtype)
