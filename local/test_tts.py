import asyncio
import edge_tts

async def main():
    communicate = edge_tts.Communicate(
        "Hello this is a test voice",
        "en-US-JennyNeural"
    )
    await communicate.save("test.mp3")
    print("DONE")

asyncio.run(main())
