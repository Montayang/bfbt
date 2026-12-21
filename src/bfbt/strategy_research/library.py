"""Task-local, versioned strategy recipes from supported operators."""
from typing import Literal
from pydantic import Field
from bfbt.config.common import StrictModel
from bfbt.data.hashing import content_sha256
from bfbt.strategy_research.contracts import StrategySpec, FileRef
from bfbt.strategy_research.runtime import reference, write_json, publish_manifest, verify_manifest
from bfbt.strategy_research.rules import capabilities

class RecipeDefinition(StrictModel):
    version: Literal["strategy-recipe/v1"]="strategy-recipe/v1"
    name: str=Field(min_length=1)
    description: str=Field(min_length=1)
    hypothesis: str=Field(min_length=1)
    input_conditions: tuple[str,...]=Field(min_length=1)
    strategy: StrategySpec
    source_refs: tuple[FileRef,...]=()
    example_request: str=Field(min_length=1)
    author: str=Field(min_length=1)


def publish_recipe(ctx,recipe:RecipeDefinition,*,allow_write=False):
    if not allow_write:raise PermissionError("recipe publication requires write authorization")
    for ref in recipe.source_refs:ctx.verify(ref)
    identity=content_sha256(recipe);root=ctx.output("strategy-library/recipe-"+identity[:24])
    with ctx.writer():
        if (root/"manifest.json").exists():verify_manifest(ctx,reference(root/"manifest.json"));return reference(root/"manifest.json")
        root.mkdir(parents=True,exist_ok=False)
        write_json(root/"recipe.json",recipe.model_dump(mode="json"),immutable=True)
        publish_manifest(root,{"version":"strategy-recipe-artifact/v1","identity":identity,"recipe":recipe.model_dump(mode="json"),
            "publication_scope":"task-local; shared-library approval and release belong to management"})
    return reference(root/"manifest.json")


def discover(ctx,refs=()):
    values=[]
    for ref in refs:
        manifest=verify_manifest(ctx,ref)
        if manifest["version"]!="strategy-recipe-artifact/v1":raise ValueError("not a strategy recipe")
        recipe=RecipeDefinition.model_validate(manifest["recipe"])
        if content_sha256(recipe)!=manifest["identity"]:raise ValueError("recipe identity mismatch")
        values.append({"identity":manifest["identity"],"definition":recipe.model_dump(mode="json"),"manifest":ref.model_dump(mode="json")})
    return {**capabilities(),"recipes":values}
