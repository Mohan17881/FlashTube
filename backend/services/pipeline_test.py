import asyncio
import json
from transcript_service import YouTubeTranscriptService
from ai_service import GeminiFlashcardService


async def create_flashcards_from_youtube(youtube_url: str) -> dict:
    transcript_service = YouTubeTranscriptService()
    ai_service = GeminiFlashcardService()

    # Step 1: Scrape & clean subtitles (returns List[str])
    print(f"Fetching transcript for: {youtube_url}")
    transcript_chunks = await transcript_service.get_transcript_chunks(youtube_url)

    # Step 2: Send list directly to your Gemini AI service
    print(f"Extracted {len(transcript_chunks)} lines. Generating flashcards...")
    flashcard_deck = await ai_service.generate_flashcards(transcript_chunks)

    return flashcard_deck


if __name__ == "__main__":
    test_url = "https://youtube.com/uvb00oaa3k8"  # Example FastAPI tutorial
    result = asyncio.run(create_flashcards_from_youtube(test_url))
    print(json.dumps(result, indent=2))
