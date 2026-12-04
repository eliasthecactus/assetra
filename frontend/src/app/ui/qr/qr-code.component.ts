import { afterRenderEffect, Component, ElementRef, input, viewChild } from '@angular/core';
import { toCanvas } from 'qrcode';

/** Renders a QR code onto a canvas (no data: URLs, CSP friendly). */
@Component({
  selector: 'app-qr-code',
  template: `<canvas #canvas role="img" [attr.aria-label]="label()"></canvas>`,
  styles: `
    canvas {
      display: block;
      background: #fff;
      border-radius: 4px;
    }
  `,
})
export class QrCodeComponent {
  readonly value = input.required<string>();
  readonly label = input('');
  readonly size = input(200);

  private readonly canvas = viewChild.required<ElementRef<HTMLCanvasElement>>('canvas');

  constructor() {
    afterRenderEffect(() => {
      const el = this.canvas().nativeElement;
      void toCanvas(el, this.value(), { width: this.size(), margin: 2, errorCorrectionLevel: 'M' }).catch(() => undefined);
    });
  }
}
