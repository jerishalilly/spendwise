import os
from dotenv import load_dotenv
from google import genai

load_dotenv()

api_key = os.getenv("GEMINI_API_KEY")
model = os.getenv("GEMINI_MODEL")

if not api_key:
    print("API KEY NOT FOUND")
else:
    try:
        client = genai.Client(api_key=api_key)

        response = client.models.generate_content(
            model=model,
            contents="Say Hello"
        )

        print("GEMINI API CONNECTED SUCCESSFULLY!")
        print(response.text)

    except Exception as e:
        print("API ERROR:", e)