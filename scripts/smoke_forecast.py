import torch
from chronos import ChronosBoltPipeline


def main():
    model = ChronosBoltPipeline.from_pretrained(
        "amazon/chronos-bolt-small",
        device_map="cpu",
    )
    closes = torch.linspace(100, 120, steps=128)
    quantiles, _ = model.predict_quantiles(
        closes,
        prediction_length=5,
        quantile_levels=[0.1, 0.5, 0.9],
    )

    assert quantiles.shape == (1, 5, 3), quantiles.shape
    assert torch.isfinite(quantiles).all(), quantiles
    assert (quantiles.diff(dim=-1) >= 0).all(), quantiles

    print(quantiles[0])


if __name__ == "__main__":
    main()
