"""Network definition (same as train.build; duplicated so CPU export does not need the modal package)."""
def build(arch, nf, nl1, hdr, pretrained=False):
    import torch, torch.nn as nn, timm
    class Net(nn.Module):
        def __init__(s):
            super().__init__()
            s.b = timm.create_model(arch, pretrained=pretrained, num_classes=0, in_chans=1)
            d = s.b.num_features; s.hdr = hdr; din = d * (2 if hdr else 1)
            s.drop = nn.Dropout(0.2); s.form = nn.Linear(din, nf); s.l1 = nn.Linear(din, nl1)
        def forward(s, x, h=None):
            f = s.b(x)
            if s.hdr: f = torch.cat([f, s.b(h)], 1)
            f = s.drop(f); return s.form(f), s.l1(f)
    return Net()
