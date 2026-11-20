from chronos import ChronosBoltPipeline as cbp
from transformers import pipeline

def main():
    cbp.from_pretrained("amazon/chronos-bolt-small", device_map="cpu")
    pipeline("sentiment-analysis", model="ProsusAI/finbert", device=-1)

if __name__ == "__main__":
    main()