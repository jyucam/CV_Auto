from datetime import datetime
from typing import Annotated, Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ContractModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class TextPart(ContractModel):
    type: Literal['text']
    text: str


class Message(ContractModel):
    role: Literal['system', 'user', 'assistant']
    content: str | Annotated[list[TextPart], Field(min_length=1)]


class JSONSchema(ContractModel):
    name: str
    schema_: dict = Field(alias='schema')
    strict: bool | None = None
    description: str | None = None

    @model_validator(mode='after')
    def check_schema(self):
        try:
            Draft202012Validator.check_schema(self.schema_)
        except SchemaError:
            raise ValueError('Expected a valid Draft 2020-12 schema.') from None
        # A request schema must not cause the local validator to fetch remote resources.
        def check_refs(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in ('$ref', '$dynamicRef') and (not isinstance(item, str) or not item.startswith('#')):
                        raise ValueError('Only local JSON Schema references are supported.')
                    if key not in ('const', 'enum', 'default', 'examples'):
                        check_refs(item)
            elif isinstance(value, list):
                for item in value:
                    check_refs(item)
        check_refs(self.schema_)
        return self


class ResponseFormat(ContractModel):
    type: Literal['text', 'json_object', 'json_schema'] = 'text'
    json_schema: JSONSchema | None = None

    @model_validator(mode='after')
    def schema_matches_type(self):
        if (self.type == 'json_schema') != (self.json_schema is not None):
            raise ValueError('Include json_schema only for the json_schema response format.')
        return self


class ChatRequest(ContractModel):
    model: str = Field(min_length=1)
    messages: list[Message] = Field(min_length=1)
    stream: Literal[False] = False
    n: Literal[1] = 1
    response_format: ResponseFormat = Field(default_factory=ResponseFormat)
    max_tokens: int | None = Field(default=None, gt=0)
    temperature: float | None = None
    top_p: float | None = None
    seed: int | None = None
    user: str | None = None

    @property
    def ignored(self) -> list[str]:
        return [key for key in ('temperature', 'top_p', 'seed', 'user') if key in self.model_fields_set]


class Usage(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated: Literal[True] = True


class AssistantMessage(BaseModel):
    role: Literal['assistant'] = 'assistant'
    content: str | None
    refusal: str | None = None


class Choice(BaseModel):
    index: Literal[0] = 0
    message: AssistantMessage
    finish_reason: Literal['stop', 'content_filter']


class ChatCompletion(BaseModel):
    id: str
    object: Literal['chat.completion'] = 'chat.completion'
    created: int
    model: str
    choices: list[Choice]
    usage: Usage


class ModelInfo(BaseModel):
    id: str
    object: Literal['model'] = 'model'
    owned_by: Literal['local-proxy'] = 'local-proxy'


class ModelsResponse(BaseModel):
    object: Literal['list'] = 'list'
    data: list[ModelInfo]


class Health(BaseModel):
    http_ok: bool = True
    adapter_state: str
    backend: str
    identity_class: str | None = None
    queue_depth: int
    calls_today: int
    daily_cap: int
    last_success_at: datetime | None
    adapter_version: str
