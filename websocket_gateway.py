import argparse
import asyncio

from dotenv import load_dotenv

from agent_service import AgentKernel, KernelSettings, SessionManager, WebSocketGateway

load_dotenv()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Jack Agent WebSocket Gateway")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Host interface to bind.")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on.")
    parser.add_argument("--provider", type=str, help="Provider name from providers.json", default=None)
    parser.add_argument("--model", type=str, help="Model name to pass to the selected provider", default=None)
    parser.add_argument("--model-profile", type=str, help="Model profile from providers.json", default=None)
    parser.add_argument("--providers-config", type=str, help="Path to providers.json", default="providers.json")
    return parser


async def main() -> None:
    args = build_parser().parse_args()

    kernel = AgentKernel(
        KernelSettings(
            providers_config=args.providers_config,
            provider=args.provider,
            model=args.model,
            model_profile=args.model_profile,
        )
    )
    manager = SessionManager(kernel=kernel, entrypoint="websocket")
    gateway = WebSocketGateway(
        manager=manager,
        host=args.host,
        port=args.port,
    )

    try:
        await gateway.start()
        print(f"WebSocket gateway listening on ws://{args.host}:{gateway.bound_port}")
        await gateway.serve_forever()
    finally:
        await gateway.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
