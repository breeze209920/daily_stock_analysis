import re

file_path = "api/v1/endpoints/agent.py"
with open(file_path, "r", encoding="utf-8") as f:
    content = f.read()

old_block = """        try:
            from src.agent_src.llm.service import llm_service
            if not getattr(llm_service, '_initialized', False):
                await llm_service.initialize()

            workflow_name = request.workflow_name
            parameters = request.parameters

            await queue.put({
                "type": "stage_start",
                "stage": workflow_name,
                "message": f"Starting workflow {workflow_name}...",
            })

            import importlib

            WORKFLOW_MAP = {
                "market_review": ("src.agent_src.workflows.review_workflow", "ReviewWorkflow"),
                "stock_deep_dive": ("src.agent_src.workflows.stock_deep_dive", "StockDeepDiveWorkflow"),
            }

            if workflow_name not in WORKFLOW_MAP:
                raise ValueError(f"Unknown workflow: {workflow_name}")

            module_path, class_name = WORKFLOW_MAP[workflow_name]
            module = importlib.import_module(module_path)
            WorkflowClass = getattr(module, class_name)

            workflow = WorkflowClass(llm_service)

            if hasattr(workflow, "run"):
                result = await workflow.run(**parameters)
                content = result.get("report", "")
                success = "errors" not in result or not result["errors"]
                error = str(result.get("errors", [])) if not success else None
            elif hasattr(workflow, "execute"):
                result = await workflow.execute(parameters)
                success = result.success
                if result.data and "report" in result.data and result.data["report"]:
                    content = result.data["report"]
                elif result.data and "analysis" in result.data and result.data["analysis"]:
                    content = result.data["analysis"]
                else:
                    content = ""
                error = result.error
            else:
                raise ValueError(f"Workflow {workflow_name} has no valid execution method")"""

new_block = """        try:
            from src.nodes.inference.graph.stock_analysis import StockAnalysisGraph
            
            workflow_name = request.workflow_name
            parameters = request.parameters

            await queue.put({
                "type": "stage_start",
                "stage": workflow_name,
                "message": f"Starting workflow {workflow_name}...",
            })

            graph = StockAnalysisGraph()
            await graph.initialize()

            def _progress_callback(progress: float, message: str):
                asyncio.run_coroutine_threadsafe(
                    queue.put({
                        "type": "stage_start",
                        "stage": "running",
                        "message": message,
                    }),
                    loop
                )

            if workflow_name == "market_review":
                result = await graph.analyze_market(
                    task_id=session_id, 
                    progress_callback=_progress_callback
                )
            elif workflow_name == "stock_deep_dive":
                ts_code = parameters.get("ts_code")
                if not ts_code:
                    # try symbol
                    ts_code = parameters.get("symbol", "")
                if not ts_code:
                    raise ValueError("Missing 'ts_code' for stock_deep_dive")
                
                result = await graph.analyze_stock(
                    ts_code=ts_code,
                    task_id=session_id,
                    progress_callback=_progress_callback
                )
            else:
                raise ValueError(f"Unknown workflow: {workflow_name}")

            success = True
            content = result.get("report", "") or result.get("analysis", "") or str(result)
            error = None"""

content = content.replace(old_block, new_block)

with open(file_path, "w", encoding="utf-8") as f:
    f.write(content)

print("Patched agent.py")
